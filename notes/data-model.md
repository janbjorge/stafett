# Stafett data model

Source of truth: `backend/migrations/0001_schema.sql`. Applied once by
`backend/src/stafett/adapters/persistence/schema.py` and recorded in
`stafett_schema_migrations`.

The schema is two halves. The first is pgqueuer's own schema, vendored verbatim
from `pgq sql install`; the queue engine owns all queue state. The second half
is Stafett's own tables, which own only what pgqueuer has nowhere to put: who
owns a job, and where it was going.

## Tables and relationships

```
┌──────────────┐ 1    engine_job_id    0..1 ┌──────────┐
│ stafett_jobs │────────────────────────────│ pgqueuer │
└──┬────────┬──┘  soft 1:1; queue row       └──┬────┬──┘
   │        │     deleted on success           │    │
   │        │ 1                              1 │    │
   │        │      one log row per             │    │
   │        │      attempt (soft:              │    │
   │        │      engine_job_id = job_id)     │    │
   │        ▼ 0..*                        0..* ▼    │
   │      ┌──────────────────────────────────┐      │
   │      │           pgqueuer_log           │      │
   │      └─────────────────┬────────────────┘      │
   │                        │                       │
   │ view over              │ LATERAL:              │ LEFT JOIN
   │ (1:1)                  │ newest row + count    │ (0..1)
   ▼                        ▼                       ▼
┌────────────────────────────────────────────────────┐
│              stafett_job_state (VIEW)              │
└────────────────────────────────────────────────────┘

standalone: stafett_api_tokens, stafett_schema_migrations,
            pgqueuer_statistics, pgqueuer_schedules
```

`pgqueuer_schedules` is engine-side cron, vendored with the rest of
pgqueuer's schema. Nothing writes to it since ADR 0045 removed Stafett's
recurring schedules; it stays available to adapters for internal periodic
work and is never modeled in the stafett domain.

Every relationship above is **soft**: there is not a single foreign key in the
schema. `stafett_jobs.engine_job_id` points at `pgqueuer.id` but has no FK
because pgqueuer deletes the queue row on successful delivery while the ledger
row outlives it.

### Columns

**`pgqueuer`** — the queue row, one per active delivery:

| column | type | notes |
| --- | --- | --- |
| `id` | bigserial PK | `stafett_jobs.engine_job_id` points here |
| `priority` | int | |
| `queue_manager_id` | uuid | |
| `created`, `updated`, `heartbeat`, `execute_after` | timestamptz | `execute_after` carries delay and backoff |
| `status` | `pgqueuer_status` enum | |
| `entrypoint` | text | |
| `dedupe_key` | text | unique while queued/picked |
| `payload` | bytea | the request body (Envelope) |
| `headers` | jsonb | |
| `attempts` | int | resets on requeue; not what we report |

**`pgqueuer_log`** — one row per attempt:

| column | type | notes |
| --- | --- | --- |
| `id` | bigint PK | |
| `created` | timestamptz | |
| `job_id` | bigint | = `pgqueuer.id`, no FK |
| `status` | enum | |
| `priority` | int | |
| `entrypoint` | text | |
| `traceback` | jsonb | attempt detail |
| `aggregated` | bool | |

**`stafett_jobs`** — the ledger: ownership and destination:

| column | type | notes |
| --- | --- | --- |
| `id` | uuid PK | the public job id |
| `engine_job_id` | bigint, unique | = `pgqueuer.id`, no FK |
| `tenant_id` | text | |
| `url` | text | |
| `created_at` | timestamptz | |
| `last_status_code` | int | last delivered attempt |
| `last_latency_ms` | int | CHECK >= 0 |
| `updated_at` | timestamptz | trigger-touched |

**`stafett_job_state`** — a view, not a table:

| column | type | notes |
| --- | --- | --- |
| `id` | uuid | = `stafett_jobs.id` |
| `status` | text | derived; precedence table below |
| `attempts` | bigint | counted from `pgqueuer_log` |

**`stafett_api_tokens`**:

| column | type | notes |
| --- | --- | --- |
| `id` | uuid PK | |
| `tenant_id` | text | |
| `name` | text | 1..80 chars |
| `prefix` | text | masked fragment for display |
| `digest` | bytea, unique | sha256 |
| `created_at`, `revoked_at`, `last_used_at` | timestamptz | |

`stafett_schema_migrations` (`name` PK, `applied_at`) records applied
migration files. `pgqueuer_statistics` and `pgqueuer_schedules` are vendored
engine bookkeeping; the schedules note above covers the latter.

## Ownership split

| Concern | Owner |
| --- | --- |
| status, attempts, priority, execute_after, dedupe_key | `pgqueuer` |
| request body, request headers | `pgqueuer.payload` / `.headers` |
| per-attempt history, tracebacks | `pgqueuer_log` |
| tenant, destination URL, enqueue time | `stafett_jobs` |
| last delivered attempt's HTTP code + latency | `stafett_jobs` |
| auth tokens | `stafett_api_tokens` |

Nothing in `stafett_jobs` may duplicate queue state. The three columns that do
restate something pgqueuer knows (`url`, `created_at`, `tenant_id`-adjacent
facts) exist only because the queue row disappears on success and
`pgqueuer_log` has no tenant, url, or payload.

## Job lifecycle (what gets written when)

```
POST /enqueue
      │
      ▼
┌────────────────────────────────┐
│ INSERT stafett_jobs            │
│ + enqueue pgqueuer row         │
└───────────────┬────────────────┘
                │ worker dequeues
                ▼
        ┌───────────────┐
        │  HTTPS POST   │
        └───┬───────┬───┘
       2xx  │       │  failure
            ▼       ▼
┌────────────────────┐ ┌───────────────────────────────┐
│ queue row DELETED, │ │ log row 'exception';          │
│ log row            │ │ requeue with backoff, or mark │
│ 'successful',      │ │ the engine row 'failed' when  │
│ stafett_jobs.last_*│ │ the budget is exhausted       │
│ written            │ └───────────────────────────────┘
└────────────────────┘
```

Both the insert and the success write fire the `stafett_jobs` notify trigger
(`{job_id, tenant_id}` only); API and dashboard SSE wake and re-read. The
status at any instant is not stored anywhere in this flow — it is read from
`stafett_job_state`, next section.

## Derived status (`stafett_job_state`)

One view definition so read models, API, and DLQ cannot disagree.

Precedence: a live queue row wins; once it is gone the newest log row decides;
a job with neither has only just been inserted:

| Condition | status |
| --- | --- |
| `q.status = 'picked'` | `delivering` |
| `q.status = 'failed'` | `dead` |
| `q.status = 'queued'` and attempts > 0 | `retrying` |
| `q.status = 'queued'` | `queued` |
| no queue row, newest log `successful` | `delivered` |
| no queue row, newest log `exception` | `dead` |
| no queue row, newest log `canceled`/`deleted` | `canceled` |
| neither | `queued` |

`attempts` is counted from `pgqueuer_log`, not read off the queue row, because
pgqueuer resets its counter on requeue and an operator replaying a job expects
the count to keep climbing. Counted rows: `successful`, `exception`, `failed`,
plus `queued` rows that carry a traceback (a retry, as opposed to a plain
enqueue/requeue which has none).

## Triggers and notifications

| Trigger | Table | Timing | Effect |
| --- | --- | --- | --- |
| `tg_pgqueuer_changed` | `pgqueuer` | AFTER I/U/D/TRUNCATE, statement-level | `NOTIFY ch_pgqueuer` (upstream's dequeue wake-up) |
| `stafett_jobs_touch_updated_at` | `stafett_jobs` | BEFORE INSERT/UPDATE, row | sets `updated_at = now()` |
| `stafett_jobs_notify` | `stafett_jobs` | AFTER INSERT/UPDATE, row | `NOTIFY stafett_jobs` with `{job_id, tenant_id}` |

The change feed sits on the ledger, not on `pgqueuer`: the ledger takes one
write per job per attempt, while pgqueuer's table is the dequeue hot path.
Payload is identifiers only: subscribers use it as a wake-up and re-read
committed state, so nothing can leak a body, destination, or header (and NOTIFY
caps at 8000 bytes).

## Indexes worth knowing

**pgqueuer (all partial, all serving the dequeue path):**
- `(priority ASC, id DESC) WHERE status='queued'`
- `(updated ASC, id DESC) WHERE status='picked'` (stuck-job reclaim)
- `(entrypoint, priority DESC, id ASC) WHERE status='queued'`
- `(entrypoint, execute_after) WHERE status='queued'`
- unique `(dedupe_key) WHERE status IN ('queued','picked') AND dedupe_key IS NOT NULL`

**Stafett:**
- `stafett_jobs (engine_job_id)` unique (enforces the 1:1 mapping)
- `stafett_jobs (tenant_id, created_at DESC)` (job list)
- `stafett_jobs (tenant_id, updated_at DESC)` (change-feed catch-up)
- `stafett_api_tokens (digest)` unique (auth lookup)

## Migration policy

Pre-alpha: edit `0001_schema.sql` in place and wipe the local DB rather than
appending a numbered fix-up (see `agents.md`). The generated pgqueuer half is
not idempotent (bare `CREATE TYPE` / `CREATE TABLE`), so the runner applies each
file once under advisory lock `5741135` and records it in
`stafett_schema_migrations`. Regenerate the vendored half by re-running
`uv run --frozen pgq sql install` and replacing everything between the markers;
do not hand-edit it.
