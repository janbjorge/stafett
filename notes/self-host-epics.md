# Self-hosted pivot: epics

**Date:** 2026-10-24
**Status:** proposal. Each epic becomes a GitHub issue (label `epic`, its
actions as a checklist) once approved.
**Model:** `notes/self-host-model.md`. **Plan and validation gate:**
`notes/self-host-mvp-plan.md`.

## Scope decision (2026-10-24)

The MVP is a free product that people still register for. As the user put it:
"I still want some kind insight metrics to useage, or have them register,
so we at some point can have ppl. migrate to paid keys."

- **In the MVP:**
  - The worker and its HTTP enqueue API.
  - Registration on stafett.dev.
  - A free license key for every install (the worker needs one to start).
  - Usage reporting: counts and versions only.
  - A keys and usage page for users, and an operator overview for us.
- **Deferred (paid version, at the end of this file):**
  - Prices, Polar checkout, and the free-allowance enforcement.
  - P0, the Polar-as-portal question.

  Keys and reporting exist now, so going paid later means switching on
  billing over data we already have. No user has to migrate.

## Dependency order

```text
E0 decide ─┬─► E1 schema ─────────────► E2 worker ─────┬─► E4 cut ─► ES simplify ─► E6 package ─► E8 launch
           ├─► E3 key + usage (deferred) ───────────────┤                                ▲
           └─► E5 portal: register and onboard ─────────┴─► E7 docs and site ────────────┘
```

- E1 and E2 must pass before E4 deletes anything.
- E3 and E5 share one contract: the key format and `POST /v1/usage`. ADR
  0002 fixes it, so the two can proceed in parallel.
- ES restructures the worker after E4.
- Sizes are relative: S (about a day), M (a few days), L (a week or more).
  They are guesses, not estimates.

## Cross-cutting rules for every epic

- **Two deliverables.**
  - The worker image (customer-run).
  - The portal (we run it on Fly, `web_app`, as today).

  The worker image contains no portal code or dependencies.
- **Delivery never depends on the portal.** The usage report is a
  background loop. A portal outage, a revoked key, or a blocked egress only
  produce log lines.
- **Only counts and versions leave the customer's infrastructure.** The
  report never contains payloads, URLs, headers, or job ids. The docs state
  exactly what is sent.
- **Migrations:**
  - The data plane has no migration files: `pgq upgrade` installs and
    upgrades it, and customer databases are never wiped (ADR 0004).
  - The portal database stays pre-alpha (edit `0001` in place) until it
    has users.
- **Telemetry:** the worker has no Logfire. The portal keeps Logfire (ADR 0008).
- **House rules stay in force.** Each epic that changes an invariant updates
  AGENTS.md in the same commit:
  - commit to main
  - triple-quoted SQL
  - a test for every delivery path
  - at-least-once copy (ADR 0003)

---

## E0: Decide and freeze (S)

**Goal:** the pivot is on record and the hosted state is recoverable before
any code moves.

**In scope:** a tag, two ADRs, license, issue triage, and the agent docs.
**Out of scope:** code changes.

**Actions:**
- [ ] `git tag hosted-final` on main and push the tag. This is an
  externally visible step, so preview it first. Declined for now
  (2026-10-24); commit `a576927` is the recovery point until it exists.
- [x] ADR reset (2026-10-24): old ADRs 0001-0049 deleted and merged into a
  fresh 0001-0009. `notes/decisions/README.md` maps each old number to its
  successor.
- [x] ADR 0001, "Self-hosted on the customer's Postgres":
  - It replaces the hosted old ADRs 0024, 0026, 0004, 0033, and more.
  - Billing is deferred to ADR 0009.
  - It records the MVP's invariants:
    - Delivery depends only on the customer's Postgres and the
      destination.
    - Only counts and versions leave their infrastructure.
    - Delivery is at-least-once.
- [ ] Decide the license in ADR 0001. The proposal is Apache-2.0 for the
  whole repository. A free, self-hosted tool needs an OSI license to be
  adopted. A later paid version can still add a proprietary portal beside it.
  This replaces `LICENSE` and closes #14.
- [x] ADR 0002, "License keys and usage reporting": the contract between E3
  and E5, specified tightly enough that each side can build against it
  separately.
  - JWT EdDSA, pinned, with claims (model doc). Every tier needs a key.
    Keys never expire.
  - `POST /v1/usage` with the bearer key. The body is up to 288 5-minute
    buckets plus versions and replicas (model doc, "Usage buckets"). The key
    id comes from the token, not from the body.
  - Responses the worker must handle:
    - 2xx: accepted
    - 401: unknown or revoked key
    - 422: bad body
    - 429 and 5xx: retry next cycle
  - Semantics: each bucket is a running total, and the portal keeps the
    max per (key, bucket, counter).
- [ ] Triage the open issues using the table at the end of this file.
  Closing and editing issues is externally visible, so draft first and
  apply after approval.
- [ ] Rewrite the AGENTS.md overview, codebase map, and invariants for two
  contexts. Update the roadmap handoff block to point here.

**Done when:** the tag exists, ADRs 0001 and 0002 are accepted, issues are
triaged, and AGENTS.md describes the new shape.

---

## E1: Data plane schema (S)

**Revised 2026-10-24:** enqueue is HTTP, served by the worker (ADR 0001,
0004). The SQL functions, views, and roles this epic used to hold are cut;
operators use pgqueuer's own tools. Later the same day: Stafett ships no
SQL for the engine and no migration runner. `pgq upgrade` installs and
upgrades the schema, and the Helm chart runs it (ADR 0004).

**Goal:** the `stafett` schema installs and upgrades safely on a customer's
Postgres through pgqueuer's own interface, and a stock `pgq` can work
against it, before any worker change.

**In scope:**
- `pgq upgrade` into schema `stafett`, channel `stafett_ch_pgqueuer`
- `pgq` tooling against the schema

**Out of scope:** the enqueue route and worker changes (E2). The Helm hook
Job and the compose one-shot (E6). E3 decides how its usage and heartbeat
tables are created.

**Actions:**
- [x] Install and upgrade are `pgq upgrade` with `PGQUEUER_SCHEMA=stafett`
  and `PGQUEUER_CHANNEL=stafett_ch_pgqueuer`. It creates everything on an
  empty database, is a no-op on a current one, and holds its own advisory
  lock. Requires pgqueuer 1.6 (pinned `>=1.6`).
  - The channel must be set explicitly. Channels are database-global, and
    the default `ch_pgqueuer` would clash with a customer's own pgqueuer.
    The worker sets the same `PGQUEUER_CHANNEL`.
- [x] Privileges (tested in `test_pgq_privileges_pg.py`): the role running
  `pgq upgrade` needs either `CREATE` on the database, or ownership of a
  schema `stafett` a DBA created first (`CREATE SCHEMA stafett
  AUTHORIZATION <role>`). In the second case `pgq upgrade` skips
  `CREATE SCHEMA` on its own. No superuser and no Stafett roles. E6's
  matrix records which managed providers allow which.

- [x] Tests in `backend/tests/dataplane/` (until ES moves them to
  `worker/tests/`; testcontainer Postgres 17):
  - `pgq upgrade` on an empty database, then `pgq verify --expect present`;
    a rerun plans nothing; four concurrent upgrades converge.
  - Next to a customer's own pgqueuer in `public`: queues and NOTIFY
    channels stay separate.
  - A stock pgqueuer worker runs a job from `Queries.enqueue`; `pgq failed`,
    `pgq requeue`, and `pgq stale` work against the schema.
- [x] Finding for E2: Stafett's orjson jsonb codec (`open_connection`,
  `open_pool`) double-encodes the JSON text pgqueuer passes for `headers`,
  so the row stores the JSON string `"null"` and `pgq failed` fails to
  parse it. Connections handed to pgqueuer must not carry that codec.
  Resolved: `worker/` connects without one, and the portal codec is gone
  (no portal table has a JSON column). ADR 0007 rule 13 records it.

**Done when:** the tests above pass in CI.

---

## E2: Worker: enqueue API and delivery from the engine row (L)

**Goal:** one container accepts `POST /enqueue` and delivers from the engine
row, with no ledger and no tenant.

**In scope:**
- the single-tenant HTTP API
- envelope v1
- the `Job` model
- the worker factory
- reason strings
- private-URL toggle
- worker settings split

**Out of scope:** license and usage (E3), and deleting old code (E4).

**Status (2026-10-24):** done, CI green at `5566d8f`. `worker/` (commit `3216472`) has the
API, envelope, job store, consumer, reasons, header policy, and settings:
`api.py`, `envelope.py`, `jobs.py`, `consumer.py`, `delivery.py`, `main.py`.
`pgqueuer_worker.py` became `consumer.py` plus `main.py`.
- [x] API tests: `worker/tests/test_api_pg.py`.
- [x] `worker/` in pre-commit and CI (`worker-*` hooks, `worker-lint` and
  `worker-test` jobs).
- [x] Delivery-path tests on API-enqueued jobs, and the end-to-end test:
  `worker/tests/test_end_to_end_pg.py` (success, retry→DLQ→replay, backoff,
  unknown envelope version). Finding: a `requeue_jobs` replay is picked up
  on the 5 s dequeue poll, not at once.
- [x] `STAFETT_CONCURRENCY` checked: pgqueuer's entrypoint
  `concurrency_limit` is database-wide, so the worker now caps each process
  with `max_concurrent_tasks` (minimum 2) and replicas add capacity.
  Tested in `test_end_to_end_pg.py`.

**Actions:**
- [x] HTTP API, single-tenant (ADR 0004), from `adapters/api/`:
  - `POST /enqueue`: validate (limits and header rules from
    `adapters/api/schemas.py`, `http` allowed besides `https`), build
    envelope v1, then pgqueuer `Queries.enqueue` into schema `stafett` with
    entrypoint `stafett.deliver` and `on_conflict="raise"`. Answer `202`
    only after the commit. A dedupe conflict is `409`; a database error is
    `503` with nothing written.
  - `GET /jobs/{job_id}`: the derived status (model doc, "Job lifecycle")
    from the engine tables, keyed on the `bigint` id.
  - `DELETE /jobs/{job_id}`: pgqueuer's cancel (`mark_job_as_cancelled`).
  - Drop tenant resolution, bearer tokens, rate limits, the billing gate,
    `402`, and `429`. The caller arrives through one FastAPI dependency
    that returns an anonymous caller today, so opt-in auth later changes
    only that dependency.
  - Two roles, one image (decided 2026-10-24): `STAFETT_ROLE=api` serves
    the API; `STAFETT_ROLE=worker` runs the consumer and serves only
    `/healthz`. The role is required, with no default. The signing secret
    is required only for `worker`.
- [x] `DeliveryEnvelope`:
  - Add `v: Literal[1]`. Drop `hop`.
  - Decoding an unknown `v` raises a non-retryable error, so the job dies
    on its first attempt with reason `unknown envelope version`.
- [x] `Job`:
  - `id` becomes the engine `bigint` (NewType `JobId` over `int`).
  - Remove `tenant_id` and `hop`.
  - `attempts` comes from the log count, and `cycle_attempts` from the
    engine row. Same as today.
- [x] `pgqueuer_worker.py`:
  - Build `Job` from the engine job plus one log-count query.
  - Remove `PgQueuerBackend.get_by_engine_id`. The meter wiring moves to
    E3.
  - Point at the `stafett` schema with `DBSettings(db_schema="stafett")`.
    Set it explicitly, not through the environment.
- [x] Reasons: one function maps a `DeliveryOutcome` to a fixed string:
  - `HTTP <code>`
  - `timeout`
  - `connect error`
  - `unsafe url`
  - `unknown envelope version`

  Retry and DLQ both use it; `pgq` and `GET /jobs/{job_id}` show it.
- [x] Headers: drop the tenant id header that `domain/jobs/models.py` sends
  to destinations, and check the header policy for other hosted-only
  headers. Keep the Standard Webhooks headers (ADR 0003).
- [x] `STAFETT_BLOCK_PRIVATE_URLS` defaults to `false`, and `url_safety`
  runs only when it is on.
- [x] Settings: a `WorkerSettings` with only the worker's variables (model
  doc table). The worker starts with only those variables set.
- [x] One database URL (decided 2026-10-24): `DATABASE_URL` serves queries
  and LISTEN. It must be a direct connection; transaction poolers are out
  of scope (decided 2026-10-24), so no pooler latency to measure.
- [x] Tests:
  - [x] Port `test_delivery`, `test_backoff`, `test_signing`,
    `test_replay_history`, `test_dedupe`, `test_delay`, and `test_envelope`
    to jobs enqueued through the API. Now: delivery, backoff, signing, and
    replay history in `test_end_to_end_pg.py` (plus `test_delivery.py` per
    attempt); dedupe and delay in `test_api_pg.py`; `test_envelope.py`.
  - [x] API: `202` leaves exactly one committed row; a forced database error
    answers `503` and leaves none; a live `dedupe_key` answers `409`;
    each limit answers `422`.
  - [x] Add an end-to-end test: `POST /enqueue`, then the real worker, then a
    local receiver checks the signature, for both retry→DLQ→replay (replay
    through pgqueuer's `requeue_jobs`) and success.

**Done when:** the end-to-end test passes, and every delivery-path test
(retry, backoff, signature, DLQ, replay) is green against API-enqueued jobs.

---

## E3: Worker license key and usage reporting (M)

**Goal:** the worker refuses to start without a valid key, then meters and
reports usage without ever touching delivery.

**In scope:**
- key verification
- the in-process usage counter (5-minute buckets)
- `stafett.usage` writes
- the report loop

**Out of scope:** the portal side (E5) and any pricing.

**Status (2026-10-25):** built (`3359b53`), then removed from the MVP the
same day on the user's call ("lets drop the key, major todo"). The code is
recoverable from `3359b53`; what restoring it takes is in "Deferred: license
keys and usage" below. What stays from E3: `stafett-worker setup`.
- `worker/` is one flat package, so the modules are
  `stafett_worker/licensing.py`, `usage.py`, `report.py`, and `schema.py`
  rather than `domain/` and `adapters/`.
- Tables: `stafett-worker setup` runs pgqueuer's upgrade, then creates
  `stafett.usage` and `stafett.workers` with `IF NOT EXISTS` (ADR 0004
  rule 10). Pods refuse to start until it has run.
- Both roles verify the key and heartbeat; only `worker` pods meter and
  report. `replicas` is a count per role (ADR 0002 rule 13).
- `stafett_worker/keys/` is empty: no production signing key exists yet,
  so no real key verifies. E5 creates the key pair and commits the public
  key there.

**Actions:**
- [x] Add the `pyjwt[crypto]` dependency.
  `domain/licensing.py` holds the pure types: `LicenseId` and
  `LicenseClaims`.
- [x] `adapters/licensing/verify.py`:
  - Strip `stk_`. Decode pinned to `algorithms=["EdDSA"]`, the issuer and
    audience, and the required claims.
  - Select the public key by `kid` from a bundled `licensing/keys/*.pem`
    set.
  - Errors are custom exceptions (`InvalidLicenseError(reason)`). Never log
    the key itself, only `jti`.
- [x] Startup gate in the worker factory: missing or invalid key → exit 1
  with "get a key at https://stafett.dev". Valid key → log `jti` and `sub`.
- [x] Meter:
  - An in-process counter keyed by 5-minute `bucket_start`, counting
    attempts, delivered, retried, dead, and bytes. Incremented after each
    attempt from its `DeliveryOutcome`.
  - Flush every 10 s:
    `INSERT ... ON CONFLICT (bucket_start) DO UPDATE SET attempts = stafett.usage.attempts + EXCLUDED.attempts, ...`.
  - A crash loses at most one flush interval. That undercount is
    acceptable (ADR 0002 semantics).
  - The `UsageMeterPort` stays. Its adapter changes from per-tenant rows
    in our database to `stafett.usage` in the customer's.
- [x] Report loop:
  - An asyncio task every 5 min (configurable).
  - Reads changed buckets (`reported_at IS NULL OR updated_at >
    reported_at`), oldest first, at most 288. POSTs them to the portal with
    an `httpx2` client separate from delivery.
  - Deletes reported buckets older than 7 days.
  - Adds `worker_version`, `postgres_version` (from `SHOW server_version`),
    and `replicas`. The replica count comes from a heartbeat row per worker in
    `stafett.workers`, pruned after 1 h.
  - On 2xx, set `reported_at` on the buckets sent. On 401, log an error. On anything else, log
    a warning and wait for the next cycle.
  - It never raises into the worker, and is cancelled cleanly on shutdown.
  - Report URL: `STAFETT_REPORT_URL`, default
    `https://api.stafett.dev/v1/usage`. This lets tests and staging point
    elsewhere.
- [x] Multiple replicas:
  - Each replica adds to the same row, because counts are additive.
  - Only one replica reports per cycle: `pg_try_advisory_lock`, and skip
    if the lock is taken.
- [x] Tests:
  - Verification: valid key, `alg: none`, HS256 with the public key as the
    secret, unknown `kid`, wrong `aud`, wrong `iss`, missing `jti`, tampered
    payload.
  - Startup refuses to start without a key.
  - Counter: attempts land in the right bucket across a 5-minute boundary.
    Two workers add to the same bucket.
  - Reporter:
    - Only changed buckets are sent.
    - A 500, then a 2xx, loses nothing.
    - A one-day backlog drains over cycles.
    - A 401 does not stop delivery.
    - Reporting never blocks delivery: the endpoint hangs while a delivery
      completes.

**Done when:** a worker with a test key delivers, the `stafett.usage`
buckets match the attempts made, and a fake portal receives them.

---

## E4: Cut the hosted surface (M)

**Goal:** remove everything that only the hosted job relay and billing
needed, once E1 and E2 are green. The portal stays.

**In scope:** deletions and their tests.

**Kept** (E5 builds on these):
- The site.
- The control plane: login links, sessions, CSRF, auth attempts, and the
  operator password.
- Accounts, email, and Logfire for the portal.
- `hosts.py`. (`deploy/fly.toml` and the CI deploy job were removed
  2026-10-24: nothing deploys until E6 decides how the portal ships.)

**Out of scope:** retiring anything live.

**Status (2026-10-24):** done, pulled forward so `0001_schema.sql` matches
the model. Deviation: the backend job API was deleted outright, not kept,
because E2 moved enqueue and delivery into `worker/`. Not done here: the
public site copy and `docs/` still describe the hosted product (E7).
Lines (by shell): `backend/src` 9,372 → 3,803, `backend/tests` 10,890 → 5,203.

**Actions:**
- [x] Job API: keep it (E2 made it single-tenant). Delete what only the
  hosted version needed: tenant dependencies, the hosted OpenAPI explorer
  on the portal (`static/api-docs.js`, `/api-docs`), and `402`/`429`
  paths. The portal keeps the API origin for `/v1/usage` only.
- [x] Delete API tokens: the `ApiToken*` parts of `domain/auth.py`,
  `persistence/tokens.py`, and `stafett_api_tokens`. Keep
  `digest_secret`. `LicenseKey` (E5) replaces API tokens on the same page.
- [x] Delete the job dashboard:
  - `web/routes/jobs.py`, and the job templates and fragments.
  - `adapters/events.py` and the SSE feed.
  - `read_models.py`.
  - The job parts of `static/app.js`.
- [x] Delete the hosted parts of the job service:
  - Tenant and limit logic in `domain/jobs/service.py`; the single-tenant
    enqueue from E2 stays.
  - `views.py`, if nothing reads it.
  - Hosted `limits.py` (enqueue rate, active jobs).
  - `BillingGatedJobService`.
- [x] Delete the ledger: `persistence/jobs.py`, `PgQueuerBackend`, and
  `stafett_jobs` with its triggers, view, and notify function.
- [x] Delete preview mode: `queue/memory.py` and `queue/memory_reads.py`.
- [x] Delete billing:
  - `domain/billing.py` and `persistence/billing.py`.
  - `persistence/usage.py`, `stafett_tenant_billing`, and
    `stafett_tenant_usage`.
  - The `/pricing` page and the billing parts of `tokens_billing.py`.

  All of it is recoverable from the tag when the paid version starts.
- [x] Delete hop and tenant identity for destinations (old ADR 0032, see ADR 0005).
- [x] Delete the tests for everything above. Update
  `test_security_invariants.py`'s route lists.
- [x] Delete `deploy/fly.api.toml`, and the `api` and `worker` services from
  compose (E6 adds the new worker).
- [x] Measure the result:
  - Line counts before and after, by shell, recorded in the commit
    message.
  - `uv run mypy .` and `uv run ruff check .` are clean.
  - Run the affected test files only.

**Done when:** no module imports a deleted one, `test_architecture.py` passes,
and line counts are recorded.

---

## ES: Major simplification (L)

**Goal:** the smallest worker that does the job. E4 deletes hosted features.
ES restructures what is left, so it reads like a small tool rather than a
hollowed-out platform.

**Targets** (guesses to check by shell after the work, not measurements):
- Worker source under 1,500 lines.
- Tests under 2,500 lines.
- AGENTS.md under 100 lines.
- One worker image, and one portal deploy.

**Starting point (measured 2026-10-24, before E4):**

| Area | Lines |
|---|---|
| Domain | 2,134 |
| Web adapter | 5,987 (templates 1,706, static 1,829) |
| Tests | 10,517 |
| `app.py` | 646 |
| `config.py` | 337 (25 settings) |
| AGENTS.md | 287 |

Code has 21 `Protocol` classes. There are 49 ADRs.

**Status (2026-10-25):** done except the portal's in-memory backend (see
the gaps). Measured by shell after the work:

| Area | Target | Now |
|---|---|---|
| Worker source | under 1,500 | 1,742 (16 modules) |
| Worker tests | under 2,500 | 2,080 |
| Portal source (Python) | | 3,758 |
| Portal templates / CSS | | 492 / 731 (CSS was 1,327) |
| Portal tests | | 4,704 |
| `app.py` / `config.py` | | 382 / 250 (14 settings) |
| AGENTS.md | under 100 | 85 |
| `Protocol` classes | | worker 0, portal 6 (was 21) |
| ADRs | | 9 (was 49) |

Gaps:
- Worker source is 242 lines over. E3 added 488 lines after the target was
  set (licensing, schema, usage, report), and the eight-module table left
  out jobs, consumer, headers, and url safety.
- The portal keeps its in-memory account, login-token, and auth-attempt
  repositories and their `Protocol`s, against ADR 0007 rule 4. About 1,650
  lines of login and session tests run on them. E5 reshapes accounts into
  customers and keys, so the move to Postgres-backed tests belongs there.
- "One portal deploy" waits on E6, which decides how the portal ships.

Deviations from the target layout: `licensing.py`, not `license.py` (a
builtin's name); the pure policy is `policy.py`, the attempt `delivery.py`;
`report.py` is split from `usage.py`.

**Actions:**
- [x] S2: flat worker package.
  - Keep the delivery policy pure: retry decision, backoff, and reasons.
  - Remove every `Protocol` that has one production implementation and
    existed only for the in-memory backend.
  - Tests use `httpx2.MockTransport` and a real Postgres instead of fake
    ports.
  - Target layout (decided 2026-10-24): two top-level directories,
    `worker/` and `portal/`, each with its own `pyproject.toml`,
    `uv.lock`, and `tests/`; only the portal has `migrations/`. `backend/` goes away. The
    worker is one flat package, `worker/src/stafett_worker/`, of about
    eight modules:

    | Module | Holds |
    |---|---|
    | `api` | Enqueue, status, cancel, health routes |
    | `settings` | Worker settings |
    | `envelope` | Envelope v1 |
    | `delivery` | Policy and attempt |
    | `signing` | Standard Webhooks signing |
    | `license` | Key verification |
    | `usage` | Meter and report loop |
    | `main` | Entrypoint |

  - AGENTS.md's hexagonal rules and old ADRs 0006/0007 get an amending note.
- [x] S3: split the composition roots.
  - The worker gets `main.py`.
  - The portal keeps `app.py`, trimmed to site, control, and the usage API.
  - `config.py` splits into `WorkerSettings` and `PortalSettings`.
- [x] S3b: trim the portal to its pages:
  - landing
  - docs
  - login
  - keys and usage
  - account
  - the operator overview

  Delete templates, CSS, and JS that nothing renders. Measure CSS and
  template lines before and after.
- [x] S4: tests.
  - Rebuild around one end-to-end harness: `POST /enqueue`, then the real
    worker, then a local receiver that verifies the signature.
  - Keep focused unit tests only for pure policy: backoff, retry decision,
    and envelope decode.
  - Delete the test helpers left over from the dashboard and the in-memory
    engine (`dashboard.py`, `engine_state.py`, `polling.py`) unless the
    harness reuses them.
  - `test_architecture.py` checks the new rule: `delivery` imports no I/O
    library.
- [x] S5: dependencies.
  - The worker image installs only what the worker imports: FastAPI and
    uvicorn for its API, pgqueuer with its CLI and `web` extra for `pgq`.
    Jinja2 (beyond `pgq web`), gunicorn, Logfire, and the email libraries
    live only in `portal/pyproject.toml`.
  - Drop anything neither side imports.
- [x] S6: notes and ADRs.
  - Hosted-era notes were deleted on 2026-10-24 (read them at `a576927`).
    Re-check what is left: pricing, the brand and site notes.
  - `notes/decisions/README.md` exists (2026-10-24); keep it current.
  - Rewrite AGENTS.md to the target length: overview, commands, five or so
    invariants, and style. Everything else links to an ADR.
- [x] S7: measure.
  - Line counts after the work, by shell, against the starting table.
  - The count of `Protocol` classes and of settings.
  - Record the results in the roadmap handoff.

**Done when:** the worker package matches the target layout, the targets
are met or the gap is explained in the roadmap, and AGENTS.md describes only
what exists.

---

## E5: Portal: register and onboard (M)

**Rescoped 2026-10-25:** license keys, signing, the keys page, usage charts,
`POST /v1/usage`, and the usage half of the operator overview moved to
"Deferred: license keys and usage" below. The original actions are at
`3359b53`.

**Goal:** a person can register, log in, and get from the portal to a first
delivery on their own Postgres in minutes. We can see who registered.

**Out of scope:** keys, usage, prices, checkout, Polar, and enforcing
allowances.

**Status (2026-10-25):** done. The in-memory repositories stay for now (the
user's call: "we keep the in-memeory for now"), so that item left E5 and is
listed under ES's gaps.

**Actions:**
- [x] Rename `TenantId` to `CustomerId` across the portal, its tables, and
  the session. Done 2026-10-24; ids are now `cus_…`.
- [x] Onboarding: a signed-in customer's home (`/`) shows the quickstart:
  `setup`, the `api` and `worker` containers, and a first `curl`, with a
  copy button. The image is `WORKER_IMAGE` in `routes/account.py`; E6
  publishes it with `stafett-worker` as the entrypoint so `... setup` works.
- [x] Signup consent: the login form says signing up stores the email
  address and the last sign-in time. `/privacy` is gone, so it lives there.
- [x] Operator overview: `/accounts` and `/accounts.csv`, staff only
  (`_require_staff`), with totals; CSV cells cannot start a formula.
- [x] Tests: `tests/test_overview.py` (the done-when flow, staff only,
  customer isolation, CSV, consent) and the Postgres listing in
  `test_accounts_pg.py`.

**Done when:** a new address registers, logs in, sees the quickstart, and
shows up in the operator overview.

---

## E6: Packaging and release (M)

**Goal:** `docker run` plus a `DATABASE_URL` and a signing secret is the whole install,
on the managed Postgres people actually use.

**In scope:**
- the worker image
- compose and the Kubernetes manifest
- CI release
- the managed Postgres matrix

**Also in scope (2026-10-24):** a Helm chart for the worker, beside the
plain manifest.

**Actions:**
- [x] `deploy/Dockerfile`: add a `worker` target.
  - Only the worker's dependencies.
  - Non-root.
  - `ENTRYPOINT ["python", "-m", "stafett_worker.main"]`, so
    `docker run <image> setup` is the schema step (ADR 0004 rule 10). Not
    the `stafett-worker` script: the project is never installed into the
    venv (same layering as the portal), so the script does not exist. The
    portal's quickstart depends on this, and on the name
    `ghcr.io/janbjorge/stafett:edge`.
  - The portal target stays as it is, and stays the default (last) stage.
- [ ] CI:
  - [x] `worker-image` job: build `--target worker`, then smoke it against
    Postgres: the API refuses to start before setup, setup runs twice, both
    roles answer `/healthz`.
  - Publishing is deferred (user, 2026-10-26): build, never push. Nothing
    goes to ghcr until the user asks. Until then the portal quickstart's
    `ghcr.io/janbjorge/stafett:edge` does not resolve, and the examples build
    the image from this repo.
    - [ ] Push it to `ghcr.io/janbjorge/stafett` with the `edge` tag on main.
    - [ ] Release tags `vX.Y.Z` push `X.Y.Z` and `latest`.
- [x] `examples/quickstart/docker-compose.yml`: Postgres 17, an `api` and a `worker` service,
  and a tiny receiver that verifies signatures. Running
  `docker compose up` plus one `curl -X POST localhost:8000/enqueue` shows
  a delivery. The worker port is published on `127.0.0.1` only.
  Builds the image from the repo (not published). The receiver reuses the
  worker image (`receiver.py`, stdlib server + standardwebhooks) and answers
  401 to an unsigned POST. Verified 2026-10-26: enqueue 202, delivered on
  attempt 1, receiver logged the verified id.
- [x] `examples/kubernetes/stafett-worker.yaml`: two Deployments of
  the same image (`STAFETT_ROLE=api` and `STAFETT_ROLE=worker`, 1 replica
  each), and a `ClusterIP` Service for the API only. No Ingress: the API has
  no auth (ADR 0004). The quickstart path. Changed on the way (2026-10-26):
  - No Secret in the file; the header creates it with `kubectl create
    secret generic`, so no secret lands in a repository.
  - Both roles run `setup` as an init container. With only the API's, the
    worker crashed once on a fresh install. pgqueuer's schema lock makes
    concurrent runs safe.
  - Meets the restricted Pod Security Standard. The worker's 60s grace
    period outlasts the 30s delivery timeout.
  - Verified on k3s v1.33.1 with `restricted` enforced: enqueue 202,
    delivered on attempt 1, signature verified, rollout restart clean.
- [x] `deploy/helm/stafett-worker/`: a small chart for real installs.
  - Same objects as the plain manifest. CI's `helm-chart` job lints it and
    runs `deploy/helm/check_manifest.py`, which fails if the default render
    drifts from the manifest (Helm labels and Kubernetes defaults ignored).
  - Values: image, replicas, resources, and extra `env` per role, the
    Service type and port, `existingSecret` or inline `databaseUrl` and
    `signingSecret` (required, one or the other), pull secrets,
    `nodeSelector`, `tolerations`. An inline secret change rolls the pods.
  - Setup is the same init container as the manifest, not a
    `pre-install,pre-upgrade` hook Job (decided 2026-10-26): hooks run
    before the chart's own Secret exists, so the Job could not read an
    inline `DATABASE_URL`. A failed setup fails `helm install --wait`.
  - No Ingress template until opt-in auth exists.
  - Verified 2026-10-26 on k3s v1.33.1 with `restricted` enforced: install
    with inline secrets, delivery verified, `helm upgrade` rolled the pods.
  - Publishing the chart (OCI on ghcr) is deferred with the image.
- [ ] Managed Postgres matrix. Run enqueue, deliver, DLQ, and replay on:

  | Provider | Connection |
  |---|---|
  | Supabase | direct |
  | Neon | direct |
  | AWS RDS | |

  Record:
  - which role privileges the install needs (schema `stafett`)
  - whether LISTEN works
  - polling latency without LISTEN

  The results go in a docs table. Each run uses accounts the user creates,
  which needs approval.
- [x] Local `docker-compose.yml`: replace the hosted services with `db`,
  `portal`, `api`, `worker`, and `receiver`. The file had not parsed since
  E4 (a duplicated tail). The portal stays two services (`site` :8000,
  `app` :8001, ADR 0008); the worker API is on :8002; every port binds to
  loopback; all app containers run with a read-only root. Verified
  2026-10-26: all services up, enqueue 202, delivered on attempt 1,
  receiver verified the signature.
- [ ] CI keeps the portal deploy job (#12, gate it).

**Done when:** a clean machine goes from zero to a verified delivery using
only the README, and the matrix table is filled.

---

## E7: Docs and site (M)

**Goal:** the site and docs describe the self-hosted worker, free with
registration.

**In scope:**
- README and `docs/`
- the landing page
- the privacy page

**Out of scope:** pricing and terms of sale (paid version).

**Actions:**
- [ ] README: the pitch (a self-hosted HTTP delivery queue on your own
  Postgres; no transactional-enqueue claim), the quickstart from E6, and a
  link to register.
- [ ] Landing page:
  - Self-hosted copy, "free during beta".
  - "Typically once", at-least-once (ADR 0003).
  - A register call to action.
  - Remove the hosted and pricing copy.
- [ ] `docs/getting-started.md`: register, copy the key, run the worker,
  `curl POST /enqueue`, verify a signature.
- [ ] `docs/api-reference.md`: the single-tenant routes and status codes
  (ADR 0004), no auth, and the warning to keep the port internal.
- [ ] `docs/operations.md`, new: `pgq failed`, `pgq requeue`, `pgq stale`,
  and `pgq web` against schema `stafett`, with `PGQUEUER_WEB_USER` and
  `PGQUEUER_WEB_PASSWORD` required.
- [ ] `docs/configuration.md`: the worker variables. Outbound HTTPS to
  `api.stafett.dev` is a requirement (air-gapped is out of scope).
- [ ] `docs/usage-reporting.md`, new. Show exactly what the worker sends:
  5-minute buckets with an example body, the 5-minute interval, and 7-day
  local retention. State what it never sends. Reuse
  the text on the privacy page.
- [ ] `docs/deployment.md`: compose, Kubernetes, the managed Postgres table
  from E6, the direct-connection requirement, and the expected throughput band.

- [ ] `docs/troubleshooting.md`:
  - a pooled `DATABASE_URL` (unsupported: use the direct connection)
  - report errors (401, network)
  - reading dead jobs with `pgq failed`
  - `503` from `POST /enqueue` (database unreachable)
- [ ] Privacy page: we now store emails and usage counts. Update it (#13
  for Logfire's region, #29 for doc corrections).

**Done when:** no public page mentions API tokens, the hosted queue,
`api.stafett.dev` as an enqueue endpoint, or prices. The getting-started guide works verbatim on a clean
machine.

---

## E8: Launch and measure (S, then 90 days)

**Goal:** a go/kill answer within 90 days.

**Actions:**
- [ ] Write the go/kill numbers into the roadmap before posting (plan
  "Validation gate").
- [ ] Posts:
  - Show HN
  - Supabase Discord and GitHub discussions
  - r/PostgreSQL
  - a mention in the pgqueuer README

  Draft each one first and post only after approval.
- [ ] Track weekly in `notes/launch-log.md`, from the operator overview
  plus GitHub:
  - registrations
  - active installs (reported in the last 7 days)
  - attempts per week
  - the top 10 accounts by volume (paid-conversion candidates)
  - stars
  - issues from strangers
- [ ] Decide at day 90: go (start the paid version, P0–P1), or fold
  delivery into pgqueuer.

**Done when:** the day-90 decision is recorded as an ADR.

---

## Open issue triage (proposal, from issue titles only)

"Defer (paid)" means: add a `paid-later` label and keep the issue open
without a milestone.

| # | Title (short) | Proposal |
|---|---|---|
| 5 | Fly Postgres + listener DSN | **Keep (E5)**: the portal needs its database. Drop the listener half. |
| 6 | Worker on Fly, web to prod | **Edit (E5)**: the portal goes to production. The worker is the customer's. |
| 7 | Production smoke | **Edit (E6)**: image release smoke, the matrix, and a report reaching the portal |
| 8 | Verify Resend domain | **Keep (E5)**: registration emails |
| 9 | "never stored" claim on job page | **Close**: the job dashboard is removed |
| 10 | Readiness check touches pool | **Keep (E5)** |
| 11 | Free-cap dead end | **Close**: no billing in the MVP. P1 covers allowances. |
| 12 | Gate CI deploy job | **Keep (E6)** |
| 13 | Logfire EU region | **Keep (E7)**: portal only |
| 14 | LICENSE placeholder | **Absorb (E0)**: license decision |
| 15 | Dashboard parity | **Close**: the job dashboard is removed |
| 16 | Data retention and erasure | **Edit**: accounts and usage rows (E5), plus `pgqueuer_log` retention in the customer database (E1 follow-up) |
| 17 | Rate-limit unauth API | **Absorb (E5)**: the usage endpoint, per key |
| 18 | Split impersonation flag | **Keep (E5)** |
| 19 | 100% coverage on auth files | **Keep (E5)**: add license verification |
| 20 | Numbered forward migrations | **Close**: `pgq upgrade` owns the data plane schema (ADR 0004) |
| 21 | Minimum docs set | **Absorb (E7)** |
| 22 | Pricing page defects | **Close**: the pricing page is removed in E4. P1 rebuilds it. |
| 23 | Abuse controls for live delivery | **Close**: customers deliver from their own infrastructure |
| 24 | Delivery failures in worker traces | **Close**: no worker telemetry. Reasons go to `pgqueuer_log`, shown by `pgq`. |
| 25 | Postgres RLS | **Close**: no shared job data |
| 26 | Billing writer | **Defer (paid)**: P1 |
| 27 | Lawyer review, insurance | **Edit**: privacy review now (E7, we store emails and usage). Terms of sale defer to P1. |
| 28 | Dispatch fairness | **Close**: no shared queue |
| 29 | Doc corrections, abuse pages | **Absorb (E7)** |

Milestones: replace `beta`, `beta-hardening`, and `paid-ga` with
`self-host-mvp` (E0–E8) and `paid` (P0–P1).

---

## Deferred: license keys and usage (major TODO, 2026-10-25)

Dropped from the MVP on the user's call: "lets no get stuck on the key for
now, we are still doing mvp, so lets drop the key, major todo". The design
stands in ADR 0002 and `notes/self-host-model.md`. Restoring it takes:

- Worker (all built in E3, recoverable from `3359b53`): key verification
  and the start gate, the in-process meter and `stafett.usage`, heartbeats
  in `stafett.workers`, the report loop, `STAFETT_LICENSE_KEY`,
  `STAFETT_REPORT_URL`, `STAFETT_REPORT_INTERVAL_SECONDS`, `pyjwt[crypto]`,
  and their tests (`test_licensing.py`, `test_usage_pg.py`,
  `test_report_pg.py`, the end-to-end usage tests).
- The production Ed25519 signing key pair, where the portal keeps the
  private key (Fly is gone), and a rotation runbook.
- Portal: `stafett_license_keys` and `stafett_usage_buckets` (removed from
  `0001_schema.sql`; the DDL is at `3359b53`), key issue, list, and revoke,
  the keys page, usage charts, `POST /v1/usage`, and the usage half of the
  operator overview.
- Re-decide: whether a key gates startup again (ADR 0002 rule 7), and
  whether air-gapped installs stay out of scope (ADR 0001 rule 7).

## Deferred: paid version

Not in the MVP (2026-10-24). Revisit after E8's 90-day gate says go.
Keys, accounts, and usage reporting are already in the MVP (E3, E5), so this
is billing only.

### P0: Polar as the portal (decide first when the paid version starts)


Polar already provides most of what E5 would build. These come from
retrieved Polar docs, 2026-10-24:
- **License keys as a product benefit.** Issued automatically on purchase
  or subscription, with a custom prefix. Subscription keys stay valid while
  the subscription is active and are revoked when it ends. Customers can
  view, copy, and rotate keys in Polar's customer portal. Validation is an
  online call:
  `POST /v1/customer-portal/license-keys/validate` with `organization_id`
  in the body. The page describes no offline mode.
  Source: https://polar.sh/docs/features/benefits/license-keys
- **Usage billing:** events go to meters, which go to metered prices.
  Customers see usage and estimated charges in the customer portal. Polar
  does not block usage at a quota. Blocking is the application's job, which
  matches our soft allowance.
  Sources: https://polar.sh/docs/features/usage-based-billing/introduction,
  https://polar.sh/features/usage-billing

If adopted, the shape becomes:

```text
customer ──checkout / login / keys / invoices──► Polar (customer portal)
worker ──key + usage──► usage relay (~150 lines, no database) ──events──► Polar
```

What P0 would remove from our side:
- Accounts, login links, sessions, CSRF, and auth attempts.
- Email and Resend.
- The operator password and impersonation.
- The keys page and the billing pages.
- `PriceBook`, `stafett_tenant_*`, and the portal database itself.
- Logfire, unless the relay needs it.
- The `TenantId` → `CustomerId` rename. There is nothing left to rename.

The MVP portal (E5) would shrink to the relay. This is a migration, so weigh it against what E5 already built.

What P0 reverses or changes, so it must be decided deliberately:

1. **The key changes from an offline JWT (decided 2026-10-24) to a Polar
   key validated online.** The worker can no longer verify a key without a
   network call. Proposal:
   - At startup, the worker accepts a key that has the right prefix and
     validates it in the background through the relay.
   - The last good validation is cached in `stafett.license`.
   - An invalid key logs errors and keeps delivering (invariant 2).
   - This drops the hard startup gate for anything but a missing key.
2. **ADR 0009's rule "Stafett owns the meter, never ingest attempts as
   Polar events" is reversed.**
3. **The relay is needed because Polar's event ingestion requires an
   organization access token.** That token must never ship in a customer's
   image. This is retrieved from a third-party API listing, not Polar's own
   docs; verify it.
4. **The relay converts running totals into events.** It needs either
   Polar's idempotency key on events, or a small store of the last total
   per (key, period). Unverified: check whether Polar events accept an
   external id. If they do, the relay stays without a database.
5. **Free tier:** confirm a $0 Polar product can grant a license key
   benefit. Unverified.
6. **The landing page becomes static.** A GitHub Pages page or the README
   replaces the site app. Polar hosts checkout and the customer portal.

If P0 is rejected, P1 builds on the MVP portal as written.


### P1: Billing (M)

**Goal:** turn on paid keys over the accounts, keys, and usage the MVP
already collects.

**Actions:**
- [ ] Settle the self-hosted price (model doc, open decision 1).
- [ ] Restore the billing domain from `hosted-final` (or `a576927`) (`domain/billing.py`,
  `PriceBook`, `BillingSnapshot`). `BillingPort.state` sums
  `stafett_license_usage` across an account's keys.
- [ ] Billing writer (#26): Polar checkout, the webhook into
  `apply_entitlement`, and period rollover (ADR 0009).
- [ ] Free allowance handling (model "Enforcing the free allowance"):
  - At 1×, a banner and one email per period.
  - At 2×, the account is marked `past_due`.
  - Nothing ever blocks.
- [ ] Pricing page, and terms of sale (#27).
- [ ] Tests: the 1× and 2× thresholds, and webhook entitlement.

**Done when:** an account over the free allowance can pay through Polar,
and its plan shows on the keys page.
