# Stafett data model

Source of truth: `backend/migrations/0001_schema.sql`. Applied once by
`backend/src/stafett/adapters/persistence/schema.py` and recorded in
`stafett_schema_migrations`.

The schema is two halves. The first is pgqueuer's own schema, vendored verbatim
from `pgq sql install` — the queue engine owns all queue state. The second half
is Stafett's own tables, which own only what pgqueuer has nowhere to put: who
owns a job, and where it was going.

## Entity diagram

```mermaid
erDiagram
    pgqueuer {
        bigserial id PK
        int priority
        uuid queue_manager_id
        timestamptz created
        timestamptz updated
        timestamptz heartbeat
        timestamptz execute_after
        enum status "pgqueuer_status"
        text entrypoint
        text dedupe_key "unique while queued/picked"
        bytea payload "request body"
        jsonb headers
        int attempts
    }

    pgqueuer_log {
        bigint id PK
        timestamptz created
        bigint job_id "= pgqueuer.id, no FK"
        enum status
        int priority
        text entrypoint
        jsonb traceback "attempt detail"
        bool aggregated
    }

    pgqueuer_statistics {
        bigserial id PK
        timestamptz created
        bigint count
        int priority
        enum status
        text entrypoint
    }

    pgqueuer_schedules {
        bigserial id PK
        text expression "cron"
        text entrypoint
        timestamptz next_run
        timestamptz last_run
        enum status
    }

    stafett_jobs {
        uuid id PK
        bigint engine_job_id UK "= pgqueuer.id, no FK"
        text tenant_id
        text url
        timestamptz created_at
        int last_status_code
        int last_latency_ms "CHECK >= 0"
        timestamptz updated_at "trigger-touched"
    }

    stafett_job_state {
        uuid id "VIEW"
        text status "derived"
        bigint attempts "counted from log"
    }

    stafett_api_tokens {
        uuid id PK
        text tenant_id
        text name "1..80 chars"
        text prefix "masked fragment"
        bytea digest UK "sha256"
        timestamptz created_at
        timestamptz revoked_at
        timestamptz last_used_at
    }

    stafett_schedules {
        uuid id PK
        text tenant_id
        text name
        text cron_expression
        text url
        jsonb payload
        jsonb headers
        int priority "CHECK -100..100"
        bool enabled
        timestamptz next_run_at
        timestamptz last_enqueued_at
        timestamptz created_at
    }

    stafett_schema_migrations {
        text name PK
        timestamptz applied_at
    }

    stafett_jobs ||--o| pgqueuer : "engine_job_id (soft, 1:1, queue row deleted on success)"
    stafett_jobs ||--o{ pgqueuer_log : "engine_job_id = job_id (soft, one row per attempt)"
    pgqueuer ||--o{ pgqueuer_log : "id = job_id (soft)"
    stafett_jobs ||--|| stafett_job_state : "view over"
    pgqueuer ||--o| stafett_job_state : "LEFT JOIN"
    pgqueuer_log ||--o{ stafett_job_state : "LATERAL newest + count"
    stafett_schedules ||--o{ stafett_jobs : "enqueues when due (no FK)"
    pgqueuer_schedules ||--o{ stafett_schedules : "one tick entrypoint scans due rows"
```

Every relationship above is **soft** — there is not a single foreign key in the
schema. `stafett_jobs.engine_job_id` points at `pgqueuer.id` but has no FK
because pgqueuer deletes the queue row on successful delivery while the ledger
row outlives it.

## Ownership split

| Concern | Owner |
| --- | --- |
| status, attempts, priority, execute_after, dedupe_key | `pgqueuer` |
| request body, request headers | `pgqueuer.payload` / `.headers` |
| per-attempt history, tracebacks | `pgqueuer_log` |
| tenant, destination URL, enqueue time | `stafett_jobs` |
| last delivered attempt's HTTP code + latency | `stafett_jobs` |
| auth tokens | `stafett_api_tokens` |
| per-tenant cron rules | `stafett_schedules` |

Nothing in `stafett_jobs` may duplicate queue state. The three columns that do
restate something pgqueuer knows (`url`, `created_at`, `tenant_id`-adjacent
facts) exist only because the queue row disappears on success and
`pgqueuer_log` has no tenant, url, or payload.

## Job lifecycle

```mermaid
flowchart TD
    A["POST /jobs<br/>or schedule tick"] --> B["INSERT stafett_jobs<br/>+ enqueue pgqueuer row"]
    B --> C{"pgqueuer.status"}
    C -->|queued, attempts=0| Q["queued"]
    C -->|picked| D["delivering"]
    C -->|queued, attempts>0| R["retrying"]
    C -->|failed| X["dead"]
    D --> E{"HTTP result"}
    E -->|2xx| S["queue row DELETED<br/>log row 'successful'<br/>stafett_jobs.last_* written"]
    E -->|error| L["log row 'exception'<br/>retry or exhaust"]
    L --> R
    L --> X
    S --> DEL["delivered"]
    B -.-> N["trigger: pg_notify('stafett_jobs')<br/>{job_id, tenant_id} only"]
    S -.-> N
    N --> SSE["API / dashboard SSE<br/>wakes and re-reads"]
```

## Derived status (`stafett_job_state`)

One view definition so read models, API, and DLQ cannot disagree.

Precedence — a live queue row wins; once gone the newest log row decides; a job
with neither has only just been inserted:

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

`attempts` is counted from `pgqueuer_log`, not read off the queue row —
pgqueuer resets its counter on requeue, and an operator replaying a job expects
the count to keep climbing. Counted rows: `successful`, `exception`, `failed`,
plus `queued` rows that carry a traceback (a retry, as opposed to a plain
enqueue/requeue which has none).

## Triggers and notifications

| Trigger | Table | Timing | Effect |
| --- | --- | --- | --- |
| `tg_pgqueuer_changed` | `pgqueuer` | AFTER I/U/D/TRUNCATE, statement-level | `NOTIFY ch_pgqueuer` — upstream's dequeue wake-up |
| `stafett_jobs_touch_updated_at` | `stafett_jobs` | BEFORE INSERT/UPDATE, row | sets `updated_at = now()` |
| `stafett_jobs_notify` | `stafett_jobs` | AFTER INSERT/UPDATE, row | `NOTIFY stafett_jobs` with `{job_id, tenant_id}` |

The change feed sits on the ledger, not on `pgqueuer`: the ledger takes one
write per job per attempt, while pgqueuer's table is the dequeue hot path.
Payload is identifiers only — subscribers use it as a wake-up and re-read
committed state, so nothing can leak a body, destination, or header (and NOTIFY
caps at 8000 bytes).

## Indexes worth knowing

**pgqueuer (all partial, all serving the dequeue path):**
- `(priority ASC, id DESC) WHERE status='queued'`
- `(updated ASC, id DESC) WHERE status='picked'` — stuck-job reclaim
- `(entrypoint, priority DESC, id ASC) WHERE status='queued'`
- `(entrypoint, execute_after) WHERE status='queued'`
- unique `(dedupe_key) WHERE status IN ('queued','picked') AND dedupe_key IS NOT NULL`

**Stafett:**
- `stafett_jobs (engine_job_id)` unique — enforces the 1:1 mapping
- `stafett_jobs (tenant_id, created_at DESC)` — job list
- `stafett_jobs (tenant_id, updated_at DESC)` — change-feed catch-up
- `stafett_api_tokens (digest)` unique — auth lookup
- `stafett_schedules (next_run_at) WHERE enabled` — the due-scan

## Why `stafett_schedules` is not `pgqueuer_schedules`

`pgqueuer_schedules` is unique on `(expression, entrypoint)`, carries no
payload, and its entrypoints are registered statically by a decorator.
Stafett's rows are per-tenant, created at runtime, and each holds its own
destination and body. One pgqueuer schedule ticks `stafett_schedules` every
minute and enqueues whatever is due.

## Migration policy

Pre-alpha: edit `0001_schema.sql` in place and wipe the local DB rather than
appending a numbered fix-up (see `agents.md`). The generated pgqueuer half is
not idempotent (bare `CREATE TYPE` / `CREATE TABLE`), so the runner applies each
file once under advisory lock `5741135` and records it in
`stafett_schema_migrations`. Regenerate the vendored half by re-running
`uv run --frozen pgq sql install` and replacing everything between the markers;
do not hand-edit it.
