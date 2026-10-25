# Self-hosted Stafett: domain model

> **Deferred (2026-10-25):** license keys and usage reporting are out of the
> MVP (ADR 0002). Sections below on the key, usage buckets, the report, and
> the portal's key and usage tables are the design to restore, not what
> runs. The worker has no `STAFETT_LICENSE_KEY` and sends nothing to
> stafett.dev.

**Date:** 2026-10-24
**Status:** proposal, input to ADR 0001 (self-hosted) and ADR 0002 (license keys: JWT EdDSA, usage reporting).
**Companion:** `notes/self-host-mvp-plan.md` (epics and order of work).

> **Scope (2026-10-24, revised):** the MVP includes the data plane, the
> portal (registration, free keys, usage insight), the license key, and usage
> reporting. Only billing is deferred: prices, Polar checkout, and the
> "Enforcing the free allowance" section below (epic P1 in
> `notes/self-host-epics.md`). The usage report also carries
> `worker_version`, `postgres_version`, and `replicas` (ADR 0002), so
> invariant 3 reads "only counts and versions".

## Two contexts and one string between them

```text
 stafett.dev (we run it)                 customer infrastructure (they run it)
 ┌────────────────────────┐              ┌──────────────────────────────────────┐
 │ Portal                 │              │ Data plane                           │
 │  Account ── Customer   │  license key │  worker container ── their Postgres  │
 │  Subscription (Polar)  │ ───────────► │  STAFETT_LICENSE_KEY  schema stafett │
 │  LicenseKey            │  (copy/paste)│  their apps ──POST /enqueue──► worker│
 └────────────────────────┘              └──────────────────────────────────────┘
```

Decided 2026-10-24:
- Every tier needs a key, the free tier included.
- The existing business model stays: a free allowance, then a price per
  attempt and per GB (`PriceBook` in `domain/billing.py`; the cost model is at `a576927`).

Metering a self-hosted worker means the worker reports usage to us. Four
boundary invariants hold:

1. **Delivery never waits on stafett.dev.** The worker verifies the key
   offline, using a public key built into the image. The usage report is a
   separate background loop. It never runs inside an attempt.
2. **License or billing state never stops delivery or enqueue.** A refusal
   would break the customer's own system over a billing matter.
   Over-quota usage, an expired key, or a failed report only
   produce warnings and a bill. The one hard gate: the worker does not start
   without a key that has a valid signature.
3. **Only counts and versions leave the customer's infrastructure.** The
   worker calls the stafett.dev backend for two things only: pushing usage
   metrics, and validating its license key (decided 2026-10-24). The report
   contains 5-minute usage buckets, the worker and Postgres versions, and
   the replica count. It never contains payloads, URLs, headers, or job ids.
4. **Reporting is at-least-once and idempotent.** Counts accumulate in the
   customer's database in 5-minute buckets. Each bucket is sent as a running
   total and the portal keeps the max. A missed or duplicate report is
   corrected by the next one (see "Usage buckets").

## How it connects (2026-10-24)

```text
 CUSTOMER NETWORK ─────────────────────────────────────────────────────────────┐
                                                                              │
  their apps ──POST /enqueue──►┌── STAFETT_ROLE=api ─┐ ┌── STAFETT_ROLE=worker ─┐ │
  (any language)  ◄─202/409/───│ FastAPI :8000       │ │ pgqueuer entrypoint    │ │
                    422/503    │ no auth (MVP)       │ │ "stafett.deliver"      │ │
                               │ N replicas          │ │ sign + POST + retry    │ │
                               │                     │ │ /healthz only; M repl. │ │
                               └───┬─────────────────┘ └──▲───────────┬─────────┘ │
                 DATABASE_URL only │ enqueue  LISTEN, dequeue │       │ signed POST │
                                   ▼                          │       ▼             │
                     ┌──── customer Postgres ──┴───┐   destination URL        │
                     │ schema stafett (pgqueuer's) │   (their service or a    │
                     │   pgqueuer      live jobs   │    third party)          │
                     │   pgqueuer_log  history     │                          │
                     │ channel stafett_ch_pgqueuer │                          │
                     └──▲──────────────▲───────────┘                          │
                        │ pgq upgrade  │ pgq failed / requeue / stale / web   │
              Helm hook Job            operator                               │
 ─────────────────────────────────────────────────────────────────────────────┘
        │ usage metrics + license-key validation, nothing else
        ▼
   stafett.dev backend ── portal DB (accounts, logins, keys, usage)
```

| Flow | Path | Writes |
|---|---|---|
| Install, upgrade | Helm hook → `stafett-worker setup` | pgqueuer's upgrade, then Stafett's two tables |
| Enqueue | `POST /enqueue` → validate → envelope v1 → `Queries.enqueue`, one transaction → commit → `202 {id}` | queue row + `queued` log row |
| Deliver | NOTIFY (or the poll) → dequeue → decode → signed POST | success: row deleted, log `successful` |
| Retry | 5xx, 429, timeout, connect error, under the cap → `RetryRequested(delay)` | row re-queued, engine `attempts` + 1, log row with the reason |
| Dead | 4xx, out of attempts, unsafe URL, unknown `v` → raise; `on_failure="hold"` | row `failed`, envelope kept |
| Replay | `pgq requeue`, `pgq web` | row `queued`, engine `attempts` reset |
| Cancel | `DELETE /jobs/{id}`, `pgq web` | queued only: log `canceled` |
| Status | `GET /jobs/{id}`, derived from row and log | none |
| Report | background loop → stafett.dev (E3) | Stafett-owned usage table |

| Identity | Lives in | Notes |
|---|---|---|
| Job id, `bigint` | `pgqueuer.id` | The API handle. Restarts per database. |
| `msg_id`, UUIDv7 | the envelope | Minted at enqueue, sent as `webhook-id`, the same across retries and replays. Unique across installs, so receivers that dedupe on it never drop a real delivery (decided 2026-10-24). |
| Attempts shown | count of `pgqueuer_log` rows | Only climbs |
| Retry budget | `pgqueuer.attempts` | A requeue resets it |
| Signing secret, license key | worker environment | Never in the database |

Two roles, one image (decided 2026-10-24). `STAFETT_ROLE` is required and
has no default, so every install runs at least one `api` and one `worker`
deployment. Enqueue scales with request rate; delivery scales with backlog
and receiver latency. A crashed delivery loop never takes `POST /enqueue`
down with it. API pods never hold the signing secret.

Open:
- **Ambiguous `503`.** A connection lost during `COMMIT` can leave the job
  committed after all. A retry with a `dedupe_key` answers `409`; without
  one it can queue twice.
- **A dead consumer.** A worker pod's `/healthz` answers `503` when the
  delivery loop has stopped, so liveness probes (E6) must point at it.
- **Concurrency across replicas.** `STAFETT_CONCURRENCY` (minimum 2) is
  per worker process: pgqueuer's `max_concurrent_tasks`, not the
  entrypoint's `concurrency_limit`, which pgqueuer enforces across every
  replica. One receiver can see replicas × concurrency requests at once.

## Data plane (schema `stafett` in the customer's database)

### Storage

All objects live in one schema, `stafett`. pgqueuer's objects go there through
`PGQUEUER_SCHEMA=stafett` (pgqueuer 1.6:
`pgqueuer/domain/settings.py`, `DBSettings.db_schema`). A customer's own
pgqueuer in `public` does not collide. The NOTIFY channel is database-global,
so it is set explicitly: `PGQUEUER_CHANNEL=stafett_ch_pgqueuer`, for both
`pgq upgrade` and the worker.

| Object | Owner | Role |
|---|---|---|
| `stafett.pgqueuer` | pgqueuer (`pgq upgrade`) | One row per live job: queued, picked, or failed (held). **Deleted on success.** |
| `stafett.pgqueuer_log` | pgqueuer | Append-only lifecycle: enqueue, every attempt, replay. The only history once a job succeeds. |

| `stafett.usage` | Stafett | One row per 5-minute bucket with activity (see "Usage buckets"). The worker increments it outside the engine's transaction, the same meter semantics as ADR 0002. |
| `stafett.workers` | Stafett | One heartbeat row per process, with its role, refreshed every 10 s and deleted on clean shutdown. Rows unseen for 1 h are pruned. The report counts rows seen in the last minute, per role (E3). |

`stafett-worker setup` creates both Stafett tables after pgqueuer's own
upgrade (ADR 0004 rule 10). Pods refuse to start until it has run.

**No Stafett-owned job table.** The `stafett_jobs` ledger exists for tenancy,
UUID ids, per-tenant rate windows, and the change feed. None of those survive
the pivot. The engine's `bigint` id is the job id. It stays the same across
retries and replays, because requeue updates the row in place. ADR 0004
("pgqueuer owns queue state") becomes stricter: Stafett owns no job state at
all.

**No attempt table in the MVP.** `pgqueuer_log` already has a row per attempt.
The handler's `RetryRequested(reason=...)` and `DeliveryExhaustedError(reason)`
put a reason on failure rows. MVP rule: the reason is a short, fixed-format
string such as `HTTP 503`, `timeout`, `connect error`, or `unsafe url`, so
`pgq` and `GET /jobs/{job_id}` can show it. Success rows carry no HTTP facts, which is the known gap
from the current design. Add a `stafett.deliveries` table only if users ask
for status codes or latency on successful attempts.

### Delivery envelope: `pgqueuer.payload` bytea

The enqueue route writes the envelope and the delivery loop reads it.
Replicas can run different versions during a rolling upgrade, so the
envelope carries its own version:

```json
{"v": 1, "msg_id": "<uuid7>", "url": "https://…", "payload": {…}, "headers": {"k": "v"}}
```

Changes from today's `DeliveryEnvelope`:
- Add `v`.
- Add `msg_id`, minted at enqueue and sent as `webhook-id`.

- Drop `hop`. Chain depth (old ADR 0032, see ADR 0005) prevented hosted loops between tenants.
  A customer sending to themselves is their own business.

Decode stays strict and drops unknown keys. A `v` the worker does not know is
dead on the first attempt, with reason `unknown envelope version`. It must not
be retried forever.

### Job lifecycle (derived, never stored)

| Status | Rule |
|---|---|
| `queued` | Queue row `queued`, no attempt yet |
| `retrying` | Queue row `queued`, at least one attempt in the log |
| `delivering` | Queue row `picked` |
| `dead` | Queue row `failed` (held by `on_failure="hold"`, request intact) |
| `canceled` | Queue row gone, newest log row `canceled`/`deleted` |
| `delivered` | Queue row gone, newest log row `successful` |

`GET /jobs/{job_id}` derives it in one query. Today's `stafett_job_state`
view already contains this CASE logic; port it, keyed on engine id.

Existing invariants carry over unchanged:
- Replay resets the engine counter. The visible attempt count comes from the
  log and only ever goes up (ADR 0003).
- A dead delivery must raise.
- Delivery is at-least-once (ADR 0003).

### HTTP API (public contract, ADR 0004)

The worker container serves it on port 8000, single-tenant, beside the
delivery loop. These are the existing routes in `adapters/api/jobs.py`,
minus tenants, billing, and rate limits.

| Route | Answer |
|---|---|
| `POST /enqueue` | `202 {id, status, status_url}` once committed. `409` dedupe key live, `422` invalid body, `503` database unavailable or commit failed. |
| `GET /jobs/{job_id}` | Derived status (table above), attempt count, `created_at` |
| `DELETE /jobs/{job_id}` | `204`; cancels a queued job, best effort once delivery started |
| `GET /healthz` | `{status, version}` |

```json
POST /enqueue
{"url": "https://hooks.example.com/orders",
 "payload": {"order": 42},
 "headers": {"authorization": "Bearer …"},
 "queue": {"delay_seconds": 0, "dedupe_key": "order-42"}}
```

Modelling decisions:

- **`202` means committed.** The handler calls pgqueuer's own
  `Queries.enqueue` with `on_conflict="raise"`, which writes the queue row
  and the `queued` log row in one statement (`qb.py`
  `build_enqueue_query`). The response is sent only after that commits.
  Anything else is an error code and nothing was written.
- **Validation runs before the write.** URL `http` or `https`, at most 2048
  characters; payload at most 1 MiB; at most 50 headers, each value at most
  4096 bytes; reserved and denied header names rejected (ADR 0005).
  Unsafe-destination checks stay in the delivery loop, where DNS resolves.
- **No authentication in the MVP.** The port must stay inside the
  customer's network. Auth comes later as opt-in configuration, off by
  default, behind one FastAPI dependency (ADR 0004).
- **Not atomic with the caller's writes.** An app that commits its own
  transaction and then calls `POST /enqueue` can lose the job in a crash
  between the two. SQL enqueue inside the caller's transaction is a
  possible later addition, not MVP.

### Operator tools (pgqueuer's, not ours)

Replay, cancel, and inspection use pgqueuer's own tools, shipped in the
worker image and pointed at the schema with
`PGQUEUER_SCHEMA=stafett PGQUEUER_CHANNEL=stafett_ch_pgqueuer`:

| Need | Tool |
|---|---|
| Dead jobs | `pgq failed` |
| Replay | `pgq requeue <ids>`, or the button in `pgq web` |
| Cancel | `pgq web`, or `DELETE /jobs/{job_id}` |
| Stuck jobs | `pgq stale` |
| Dashboard | `pgq web`, `pgq dashboard` (terminal) |
| Agents | pgqueuer's MCP server |

`pgq web` renders the full envelope, headers included, and its basic auth
is off unless `PGQUEUER_WEB_USER` and `PGQUEUER_WEB_PASSWORD` are both set.
The docs say to set both and keep it internal.

### Worker configuration (environment only)

| Variable | Required | Notes |
|---|---|---|
| `DATABASE_URL` | yes | The only database setting (decided 2026-10-24). Queries and LISTEN both use it. Must be a direct connection: transaction poolers break LISTEN and are not supported. |
| `STAFETT_ROLE` | yes, no default | `api` serves the HTTP API. `worker` runs delivery and serves only `/healthz`. Each deployment picks one (decided 2026-10-24). |
| `STAFETT_SIGNING_SECRET` | `worker` only | Standard Webhooks `whsec_…` (ADR 0003) |
| `STAFETT_BLOCK_PRIVATE_URLS` | no, default `false` | Self-hosted users call internal services |
| retry, timeout, and concurrency settings | no | Existing `RetryPolicy` fields |
| API auth | no, off | Not in the MVP. Reserved for opt-in auth configuration (ADR 0004). |

The signing secret lives in the worker's environment, never in the database.
Anyone who can read the database still cannot forge a delivery. MVP has one
secret per installation. Secrets per destination and key rotation come
later, if users ask.

### Domain objects that remain (`domain/jobs`)

- `DeliveryService`, `RetryPolicy`, `DeliveryOutcome`, `DeliveryDisposition`,
  `CallbackResult`, headers, `url_safety`, and errors stay.
- `Job` loses `tenant_id`, `hop`, and the UUID id. Its id becomes the engine
  `bigint`.
- `JobService` (the enqueue side) shrinks to single-tenant: validate, then
  pgqueuer's `Queries.enqueue`. No tenant, no rate limits, no billing gate.
- `TenantId`, `RecentEnqueues`, and hosted limits go. `EnqueueJob` loses
  `tenant_id` and `hop`.
- The meter port stays. Its adapter now writes `stafett.usage` in the
  customer's database rather than per-tenant rows in ours.

## Portal (stafett.dev, our database)

The portal does three things: sign-up, keys, and billing. It receives
usage reports. It holds no jobs, no API tokens for enqueue, and no dashboard
of deliveries.

```text
Account 1──1 Customer 1──1 BillingState
                     1──* LicenseKey 1──* UsageBucket (5 min)
```

| Entity | Source | Fields / notes |
|---|---|---|
| `Account` | reuse `domain/accounts.py` | Email login link and sessions, unchanged. `tenant_id` becomes `customer_id`. |
| `LoginToken`, auth attempts | reuse | Unchanged (ADR 0008) |
| `BillingState`, `PriceBook`, `BillingSnapshot` | reuse unchanged (ADR 0009) | `free`/`metered`, balance, and charge threshold stay as they are |
| `Entitlement`, `PaymentProvider` | reuse unchanged (ADR 0009) | |
| `UsageBucket` | new | One row per (key, 5-minute bucket). See "Usage buckets". A customer's usage is the sum over its keys. Hours, days, and months are aggregates of buckets. |
| `LicenseKey` | new; replaces `ApiToken` | `id`, `customer_id`, `name`, `issued_at`, `revoked_at`, `last_report_at`, `signing_kid`. It doubles as the bearer credential for the usage report endpoint. |

**`TenantId` becomes `CustomerId`.** The portal has no multi-tenant data
anymore, so "tenant" would mislead.

### License key

- **Format (decided 2026-10-24):** a JWT signed with `EdDSA` (Ed25519),
  issued and verified with PyJWT (`pyjwt[crypto]`, a new dependency). It is
  written as `stk_<jwt>`, so leaked-credential scanners can match it. The
  verifier strips the prefix before decoding. We picked JWT over PASETO
  `v4.public` because PyJWT is a mature, widely used library. Its weakness is
  that the token header names its own algorithm. Pinning the algorithm closes
  that.
- **Verification is pinned.** Every decode passes
  `algorithms=["EdDSA"]`, the expected `issuer` and `audience`, and
  `options={"require": ["iss", "aud", "sub", "jti", "iat"]}`. The `alg`
  header is never read to choose a key or an algorithm. Tests assert three
  things:
  - A token with `alg: none` is rejected.
  - A token signed HS256 with the public key used as the HMAC secret is
    rejected.
  - A token with an unknown `kid` is rejected.
- **Header:** `{"alg": "EdDSA", "typ": "JWT", "kid": "<signing key id>"}`.
- **Claims:** registered claims only.

  | Claim | Value |
  |---|---|
  | `iss` | `https://stafett.dev` |
  | `aud` | `stafett-worker` |
  | `sub` | customer id |
  | `jti` | license key id |
  | `iat` | issue time |

  There is no plan claim, because the plan can change during the month while
  the key stays the same. The portal decides what a key's usage costs at
  billing time. There is no `exp` claim either (see below).
- **Verification:** offline, in the worker, against public keys shipped in
  the image and selected by `kid`. Rotating our signing key means a new image
  that trusts both keys.
- **No expiry.** An expiring key turns a routine restart into an outage.
  Revocation happens at the portal: the report endpoint rejects a revoked
  key, and the worker logs that loudly and keeps delivering. Unpaid usage is
  a billing matter (`past_due`), not a delivery matter.
- **Shown once,** like API tokens today. A lost key is replaced by issuing a
  new one. Keys are not stored. Only their metadata is.
- **One public image.** It needs no private registry and no registry
  credentials.

### What the worker does with the key

```text
startup: read STAFETT_LICENSE_KEY
  ├─ absent                       → exit 1, "get a key at https://stafett.dev"
  ├─ bad signature / unknown kid  → exit 1, same message
  └─ valid                        → start, log key id (lid), never the key

every 5 min (background, never in an attempt):
  POST https://api.stafett.dev/v1/usage   Authorization: Bearer <key>
       {"buckets": [...changed since last ack...], "worker_version", "postgres_version", "replicas"}
  ├─ 2xx            → set reported_at on the buckets sent
  ├─ 401 revoked    → log error every cycle, keep delivering
  └─ network error  → retry next cycle, keep delivering
```

Each bucket is a running total. An outage of any length up to the worker's
7-day retention loses nothing, because the next successful report sends
every bucket not yet acknowledged.

### Usage buckets (decided 2026-10-24)

The user decided: "lets group by 5 min, agg up from that". The 5-minute
bucket is the only unit we store. Hour, day, and month are aggregates over
buckets, computed at query time.

**Bucket:** `bucket_start = date_bin('5 minutes', attempt_finished_at,
'2000-01-01 00:00:00+00')`, in UTC. An attempt counts in the bucket where it
finished.

**Counters per bucket:**

| Counter | Meaning |
|---|---|
| `attempts` | Delivery attempts finished |
| `delivered` | Attempts that ended the job as delivered (2xx) |
| `retried` | Attempts that scheduled a retry |
| `dead` | Attempts that sent the job to the DLQ |
| `delivered_bytes` | Request body bytes put on the wire (`CallbackResult.request_bytes`) |

`attempts = delivered + retried + dead` is a check, not a stored column.
Enqueue counts are not tracked in the MVP.

**Worker side (`stafett.usage`):**
- Columns: `bucket_start timestamptz PRIMARY KEY`, the five counters,
  `updated_at`, and `reported_at`.
- One table per install. The license id is not stored, because the key in
  the environment says whose it is.
- The in-process counter flushes every 10 s with
  `INSERT ... ON CONFLICT (bucket_start) DO UPDATE SET attempts = stafett.usage.attempts + EXCLUDED.attempts, ...`.
  Replicas add to the same rows.
- A bucket is "changed" when `reported_at IS NULL OR updated_at >
  reported_at`. A bucket keeps changing for up to one flush interval after
  it closes, so it can be sent twice. The portal's max makes that safe.
- Retention: delete reported buckets older than 7 days. Unreported buckets
  are kept, so an outage can still be backfilled.
- Idle buckets are never written. A quiet install costs zero rows.

**Report body:**

```json
{
  "worker_version": "0.1.0",
  "postgres_version": "17.2",
  "replicas": {"api": 2, "worker": 3},
  "buckets": [
    {"start": "2026-10-24T10:05:00Z", "attempts": 412, "delivered": 398,
     "retried": 11, "dead": 3, "delivered_bytes": 181230}
  ]
}
```

At most 288 buckets (one day) per request. A larger backlog goes out over
consecutive cycles, oldest first.

**Portal side (`stafett_usage_buckets`):** every bucket belongs to a
customer and a key (decided 2026-10-24: "these groups are per bucket per
customer").
- Columns: `id` identity primary key (ADR 0006), `customer_id`,
  `license_id`, `bucket_start`, the five counters, `received_at`.
- `customer_id` is `NOT NULL`. It is copied from the verified key's
  `stafett_license_keys` row at insert, never taken from the request body.
  A key never changes customer, so the copy cannot go stale.
- `UNIQUE (license_id, bucket_start)` is the upsert arbiter: one row per
  key per bucket.
- A customer's series is
  `SELECT bucket_start, SUM(...) FROM stafett_usage_buckets WHERE customer_id = $1 GROUP BY bucket_start`.
  Every per-customer query filters on `customer_id`, the same tenant rule
  as today (`test_security_invariants.py`).
- Upsert takes `GREATEST` per counter, so a resend or a stale lower total
  never decreases a count.
- Aggregation is a query:
  `date_bin('1 hour', bucket_start, ...)`, `date_trunc('day' | 'month', ...)`,
  `SUM(...)`. No rollup tables in the MVP.
- Retention: keep 5-minute rows for 90 days. Add a daily rollup table
  only when queries get slow or the 90 days run out.

**Volume:**
- Worst case, every bucket is busy: 288 rows per key per day. For 1,000
  keys that is 288,000 rows a day, and 25,920,000 rows over 90 days
  (computed, 2026-10-24).
- Idle buckets are skipped, so real volume is lower.
- Indexes:
  - `(license_id, bucket_start)` (the unique constraint) covers per-key
    charts.
  - `(customer_id, bucket_start)` covers per-customer charts and the
    operator overview.

### Enforcing the free allowance

The hosted model refused enqueues past the free cap. Self-hosted, a refusal
would break the customer's own system over billing (invariant 2), so it
cannot block.
Proposed instead:
- Past the allowance on the free plan, the portal emails the customer and
  shows a banner, and the worker logs a warning.
- Past twice the allowance, the portal marks the account `past_due` and the
  worker logs an error every cycle.
- Delivery never stops.

Enforcement is honor-based plus the account relationship, as with Sidekiq.
Anyone who patches the reporting out of an open-source worker is not a
customer we were going to bill anyway.

## Out of scope

- **Air-gapped customers** (decided 2026-10-24). The worker needs outbound
  HTTPS to `api.stafett.dev` to report usage. A deployment without it still
  delivers, but cannot be billed and logs a report error every cycle. The
  quickstart and configuration docs say so.

## Open decisions

1. **Price per attempt for self-hosted.** The $8 per million attempts
   ($0.30/GB) was set for a hosted service where we paid for compute and
   egress. Self-hosted, the customer pays for both. Test whether the hosted
   price still holds.
