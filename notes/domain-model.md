# Stafett — design

The landing page (`adapters/web/templates/landing.html`) is the product
contract; the model starts there and descends into mechanics.
`data-model.md` covers storage and the ADRs say why. When this doc and an
ADR disagree, the ADR wins and this doc has a bug.

All code anchors relative to `backend/src/stafett/`.

## Overview

Three parties, with clear active/passive roles that flip between the two
halves of the product:

- **Integrator** — active on the control plane. Makes, inspects, withdraws,
  and replays promises via the API and dashboard.
- **Stafett API** — reactive. Validates, admits, records. Never delivers.
- **Stafett worker** — the active party of delivery. Drives the retry loop
  against the endpoint until a terminal verdict.
- **Endpoint** — passive. Receives the signed POST and renders a verdict
  through its status code.

One central object: a **job is a delivery promise**. Enqueue hands us a
payload owed to a URL; everything the product does is keeping, reporting on,
or refusing that promise. Four concepts cover it:

| Concept | Meaning | Code name |
| --- | --- | --- |
| **Promise** | one accepted enqueue, a payload owed to a URL | `Job` (`domain/jobs/models.py:99`) |
| **Verdict** | what one delivery attempt concluded: delivered, retry, or dead | disposition (`domain/jobs/delivery.py:21`) |
| **Contract** | which failures deserve a retry, and on what schedule | `RetryPolicy` + `is_retryable` (`delivery.py:28,70`) |
| **Ledger** | every attempt recorded; derived status is read off it | `DeliveryAttempt` + `stafett_job_state` view |

The delivery guarantee is a stance: when an attempt fails in a way we cannot
verify, we retry rather than risk losing the job (at-least-once, ADR 0031).
The stable `webhook-id` (= job id, unchanged across retries) is the
compensation: it is the destination's idempotency key.

## Use cases

```
Make a promise ──includes──► Delivery loop
```

### UC1: Make a promise (user-goal)

| Aspect | Description |
| --- | --- |
| Primary Actor | Integrator |
| Input | HTTPS URL, payload, headers, optional queue options (delay, dedupe key) |
| Output | **Job** (promise id) + status URL |

1. `POST /enqueue` with a bearer `stf_` token
2. API validates (URL safety, hop depth, size limits, admission) and writes
   ledger row + queue row in one transaction
3. Returns 202 with the job id; **Delivery loop** (UC2) begins

### UC2: Delivery loop (subfunction)

| Aspect | Description |
| --- | --- |
| Primary Actor | Stafett worker |
| Input | queued **Job**, **Contract** |
| Output | one **Verdict** + **Ledger** entry per attempt, then a terminal status |

1. Dequeue the job (engine picks)
2. POST payload to the URL with the integrator's headers and a Standard
   Webhooks HMAC signature
3. 2xx → verdict `delivered`, done
4. Retryable failure (connection error, timeout, 429, 5xx) with budget left
   → back off exponentially (1 s, doubling, cap 5 min), go to 1
5. Anything else, or budget exhausted → verdict `dead`, job lands in the DLQ
   with every attempt logged

**Alternative:** the destination verifies the HMAC and dedupes on
`webhook-id`.

### UC3: Inspect a promise (user-goal)

| Aspect | Description |
| --- | --- |
| Primary Actor | Integrator |
| Input | job id |
| Output | derived status (`queued/delivering/delivered/retrying/dead/canceled`) + attempt history |

`GET /jobs/{id}`, or the dashboard (SSE keeps it live). Read off the Ledger.

### UC4: Replay a dead promise (user-goal)

| Aspect | Description |
| --- | --- |
| Primary Actor | Integrator |
| Input | dead **Job** |
| Output | the same promise re-queued with a fresh retry budget |

Same job id, so the destination's idempotency key survives. `attempts`
keeps climbing across replays; `cycle_attempts` resets (ADR 0021).

### UC5: Withdraw a promise (user-goal)

| Aspect | Description |
| --- | --- |
| Primary Actor | Integrator |
| Input | queued **Job** |
| Output | canceled Job |

`DELETE /jobs/{id}`. Unadvertised today; kept in the model because it is the
one lifecycle exit the caller controls.

Out of scope by the page's own "when not to use" section: long-running
handlers, DAGs, fan-out, orchestration, latency-sensitive inline paths. A
job is a delivery obligation, not work.

## Runtime flow

```
Integrator             Stafett API             Worker               Endpoint
    │  POST /enqueue        │                     │                     │
    │──────────────────────►│                     │                     │
    │                       │ ledger + queue row  │                     │
    │                       │ (one transaction)   │                     │
    │  202 {id, status_url} │                     │                     │
    │◄──────────────────────│                     │                     │
    │                       │   (Postgres: worker dequeues)             │
    │                       │                     │  signed HTTPS POST  │
    │                       │                     │────────────────────►│
    │                       │                     │    verdict (2xx)    │
    │                       │                     │◄────────────────────│
    │                       │                     │ log 'successful',   │
    │                       │                     │ delete queue row    │
    │  GET /jobs/{id}       │                     │                     │
    │──────────────────────►│                     │                     │
    │  "delivered"          │                     │                     │
    │◄──────────────────────│                     │                     │
```

Failures loop inside the worker column (retry with backoff) until the
Contract is exhausted; replay re-enters from the DLQ. Both are edges in the
state machine below.

## Lifecycle

```
   [*]
    │ enqueue
    ▼
┌────────┐  DELETE /jobs/{id}
│ queued │────────────────────────────► canceled  (terminal)
└───┬────┘
    │ worker picks
    ▼
┌────────────┐            2xx
│ delivering │────────────────────────► delivered (terminal)
└─┬───┬──────┘
  │   │      ▲
  │   │      │ backoff elapsed
  │   │      │
  │   │  ┌───┴──────┐     replay     ┌──────┐
  │   └─►│ retrying │◄───────────────│ dead │
  │      └──────────┘                └──────┘
  │      retryable failure,             ▲
  │      budget left                    │
  └─────────────────────────────────────┘
      non-retryable / exhausted
```

### Events (transitions)

| Event | Transition | Trigger | Action |
| --- | --- | --- | --- |
| `enqueue` | ∅ → `queued` | Integrator: `POST /enqueue` | ledger row + queue row, one transaction |
| `pick` | `queued`/`retrying` → `delivering` | engine dequeue | worker rebuilds the request from the Envelope, re-asserts URL safety |
| `delivered` | `delivering` → `delivered` | endpoint 2xx | log `successful`, delete queue row, write `last_status_code`/`last_latency_ms` |
| `retry` | `delivering` → `retrying` | retryable verdict, budget left | log the attempt, requeue with backoff (`execute_after`) |
| `dead` | `delivering` → `dead` | non-retryable verdict, or `cycle_attempts` = max | engine row marked `failed`; kept for the DLQ |
| `cancel` | `queued` → `canceled` | Integrator: `DELETE /jobs/{id}` | queue row removed, log `canceled` |
| `replay` | `dead` → `retrying` | Integrator, from the DLQ | requeue the same engine row; surviving log rows keep `attempts > 0` |

`delivered` and `canceled` are terminal; `dead` only exits via explicit
replay. A replayed job derives as `retrying`, not `queued`, because Postgres
replay reuses the engine job id and the surviving log rows keep
`attempts > 0`. The in-memory backend clones the same mechanics (retry and
replay are requeued as `queued`; `retrying` is derived at read time), so
both backends report the same status for the same history.

The enum is `domain/jobs/models.py:50`; the authoritative derivation is the
SQL view `stafett_job_state` (`migrations/0001_schema.sql:260`, precedence
table in data-model.md). Per attempt, `DeliveryService.deliver`
(`domain/jobs/service.py:116`) turns a `CallbackResult` into a disposition
via the Contract (ADR 0012).

## System views (C4)

### Context

```
┌────────────┐                     ┌────────────┐
│ Client app │                     │  Customer  │
│ (any lang) │                     │ (browser)  │
└─────┬──────┘                     └─────┬──────┘
      │ POST /enqueue                    │ magic-link login,
      │ bearer stf_ token                │ dashboard
      ▼                                  ▼
┌───────────────────────────────────────────────────┐
│  Stafett — hosted HTTP delivery queue             │
│                                                   │
│  all state ◄──► PostgreSQL                        │
│  login emails ──► Resend    traces ──► Logfire    │
└────────────────────────┬──────────────────────────┘
                         │ signed HTTPS POST,
                         │ retries, DLQ
                         ▼
              ┌───────────────────────┐
              │ Destination endpoint  │
              │ (customer's server)   │
              └───────────────────────┘
```

### Containers

One image, two processes, one database (ADR 0033: shared Postgres only).

```
            deploy/Dockerfile image (one image, two processes)
┌──────────────────────────────┐  ┌──────────────────────────────────┐
│ API + control plane          │  │ Delivery worker                  │
│ gunicorn stafett.app:app     │  │ pgq run → worker_factory         │
│ (app.py:505)                 │  │ (adapters/queue/                 │
│                              │  │  pgqueuer_worker.py:101)         │
└─────┬──────────▲─────────────┘  └───────┬────────────────┬─────────┘
      │          │                        │                │
      │ enqueue: │ LISTEN/NOTIFY          │ dequeue, POST, │ HTTPS +
      │ ledger + │ stafett_jobs           │ log attempt    │ Standard
      │ queue row│                        │                │ Webhooks HMAC
      ▼          │                        ▼                ▼
┌───────────────────────────────────────────────┐  ┌───────────────┐
│ PostgreSQL — pgqueuer_* + stafett_*           │  │  destination  │
└───────────────────────────────────────────────┘  └───────────────┘

API ──SSE──► dashboard (browser)
```

The API process never delivers and the worker never serves HTTP; the queue
table is the only coordination point (ADR 0009, 0036). HTTP is split across
three origins and two deployables (ADR 0047): the web service answers
`stafett.dev` and `app.stafett.dev` from one process, the api service answers
`api.stafett.dev` and runs the worker. The `memory_*_app` instances in `app.py`
run the same apps on in-memory fakes — no Postgres, no worker — for the preview.

### Components (backend)

Hexagonal (ADR 0007): domain modules in the middle, ports at the edge,
adapters outside. `domain/jobs` is the shared kernel.

```
                        driving adapters
 ┌────────────────┐ ┌───────────────────┐ ┌────────────────────────┐
 │ adapters/api   │ │ adapters/web      │ │ adapters/queue/        │
 │ JSON, bearer   │ │ control plane,    │ │ pgqueuer_worker        │
 │ auth           │ │ sessions          │ │ delivery loop          │
 └───────┬────────┘ └────────┬──────────┘ └───────────┬────────────┘
         └───────────────────┼────────────────────────┘
                             ▼
 ┌─────────────────────────────────────────────────────────────────┐
 │ domain/                                                         │
 │                                                                 │
 │   jobs (kernel): Job, EnqueueJob, JobStatus, DeliveryService,   │
 │                  RetryPolicy, url_safety, headers, limits       │
 │                                                                 │
 │   accounts, auth, billing ──► jobs      ratelimit ──► auth      │
 │   accounts ──► auth, email              email imports nothing   │
 └────────────────────────────┬────────────────────────────────────┘
                              │ output ports
                              ▼
 ┌──────────────┐ ┌───────────────┐ ┌───────────────┐ ┌────────────┐
 │ persistence  │ │ queue         │ │ http          │ │ email      │
 │ (Postgres)   │ │ (pgqueuer /   │ │ (httpx2,      │ │ (Resend /  │
 │              │ │  in-memory)   │ │  signing)     │ │  local)    │
 └──────────────┘ └───────────────┘ └───────────────┘ └────────────┘
                        driven adapters
```

Composition root: `build_services()` wires adapters to ports and returns a
`Services`; `create_site_app`, `create_control_app`, `create_api_app`, and
`create_web_app` build the HTTP surfaces from it, with
`open_production_services()` supplying the Postgres-backed set (all in
`app.py`). `tests/test_architecture.py` enforces the direction: domain imports
no adapters or frameworks, and `adapters/api` touches input ports only.

## Model

| Name | Type | Description |
| --- | --- | --- |
| `Job` | Entity | the Promise; `status` and `attempts` derived, never stored (`domain/jobs/models.py:99`, ADR 0036) |
| `DeliveryAttempt` | Entity | one Ledger row: one outbound POST and its result (`delivery.py:59`) |
| `Account` | Entity | email login owning exactly one tenant; soft delete (`domain/accounts.py:64`) |
| `ApiToken` | Entity | machine bearer credential (`stf_`), digest at rest (`domain/auth.py:73`) |
| `LoginToken` | Entity | one-shot magic link (`stl_`), digest at rest |
| `EnqueueJob` | Command | creates a Job (`models.py:81`) |
| `JobStatus` | Value Object | per-job derived view of the lifecycle (`models.py:50`) |
| disposition | Value Object | the Verdict: `delivered / retry / dead` (`delivery.py:21`) |
| `CallbackResult` | Value Object | what the transport returned (`delivery.py:11`) |
| `DeliveryOutcome` | Value Object | what one attempt concluded (`delivery.py:44`) |
| `RetryPolicy` | Value Object | the Contract's schedule half (`delivery.py:28`) |
| `TenantId` | Value Object | unit of isolation, quota, billing, abuse attribution (`models.py:26`) |
| `Envelope` | Value Object (adapter) | serialized HTTP request in the queue payload (`adapters/queue/envelope.py:29`) |
| `DeliveryService` | Service | attempt → disposition via the Contract (`domain/jobs/service.py:116`) |

Vocabulary rules: "tenant" is the system's isolation word, "account" is the
human's login; never use one for the other. Disposition is per-attempt,
`JobStatus` is per-job. There are two rate limiters on purpose:

| | keyed by | vocabulary | anchor |
| --- | --- | --- | --- |
| enqueue admission | tenant | `EnqueueLimits`, `RecentEnqueues` | `domain/jobs/limits.py` |
| auth throttling | subject digest (email/IP) | `AttemptLimit`, `AttemptScope` | `domain/ratelimit.py` |

### Principals: who acts

| Principal | Identity | Credential | Acts as tenant |
| --- | --- | --- | --- |
| API client | machine | `ApiToken` (`stf_…`) | the token's tenant (`adapters/api/deps.py:53`) |
| Customer | `Account` (email) | magic-link `LoginToken`, then session cookie | the account's one tenant |
| Staff operator | operator password | session with `is_staff` | `DEFAULT_TENANT_ID` (`adapters/web/routes/_shared.py:39`) |
| Destination | third party | none (receive-only) | sees `stafett-tenant` header only (ADR 0035) |

## Key design decisions

Distilled from the ADRs; the ADRs remain the record.

**1. Status is derived, never stored** (ADR 0036).
One SQL view (`stafett_job_state`) that API, dashboard, and DLQ all read.
*Alternative:* a status column maintained by application code.
*Tradeoff:* every status read joins engine tables and the view's precedence
must be understood, but read models cannot disagree.

**2. No foreign keys — soft references only.**
pgqueuer deletes the queue row on successful delivery while the ledger row
outlives it, so an FK cannot hold.
*Tradeoff:* referential integrity by convention, policed by tests.

**3. Queue engine bought, not built** (pgqueuer, ADR 0009).
Dequeue, locking, backoff scheduling, and the attempt log are the engine's;
Stafett owns only promise semantics (tenant, destination, contract).
*Tradeoff:* the engine's vocabulary leaks into the status derivation; the
boundary is policed by `test_architecture.py` (no `pgqueuer` in `domain/`).

**4. At-least-once, compensated by a stable `webhook-id`** (ADR 0031).
When failure is unverifiable, retry rather than risk loss.
*Alternative:* at-most-once.
*Tradeoff:* duplicates are possible; the receiver dedupes on `webhook-id`.

**5. The homepage is the contract** (ADR 0045).
Features with no homepage presence get cut: cron schedules (ADR 0045),
per-job priority (ADR 0046). pgqueuer-side cron and priority stay as engine
infrastructure, banned from the domain.
*Alternative:* keep dormant code for optionality.
*Tradeoff:* revival means git archaeology, but the model stays walkable.

**6. Every output port has two implementations** (ADR 0007): Postgres and
in-memory, so the preview apps and fast tests exist.
*Tradeoff:* two backends to keep honest — the lifecycle already drifted
between them (Known blur 1).

## Invariants

Each has one owner. If code elsewhere restates one, the restatement is a
cache, not a second authority.

1. **Tenant isolation.** Every read and write is scoped by `tenant_id`. Ids
   are minted (`ten_` plus 12 hex), never chosen (ADR 0004, 0035;
   `domain/jobs/models.py:26`).
2. **Queue state is pgqueuer's.** Status, attempts, priority, and scheduling
   live in the engine's tables. Stafett stores only ownership and destination
   (ADR 0036; data-model.md).
3. **Derived status has one definition.** The `stafett_job_state` view. API,
   dashboard, and DLQ read it; nobody re-derives.
4. **Destination URL is https and SSRF-safe.** `assert_safe_url`
   (`domain/jobs/url_safety.py:35`), asserted at enqueue *and* re-asserted at
   delivery because DNS can change between the two.
5. **Delivery chains are bounded.** The `stafett-hops` header, depth ≤ 3
   (`models.py:70`, ADR 0032).
6. **Secrets are digests.** API tokens and login tokens are sha-256 at rest
   with a prefix for display (`domain/auth.py:73`).
7. **`attempts` is monotonic.** Counted from the log, it survives replays;
   `cycle_attempts` is the retry budget's counter (ADR 0021).
8. **The Postgres clock is authoritative.** No wall-clock comparisons across
   processes (ADR 0043).
9. **Deleting an account revokes its tokens.** Currently enforced only by
   route orchestration (`adapters/web/routes/tokens_billing.py:149`);
   flagged in Known blur as having no domain owner.
10. **Money is integer cents** (`domain/billing.py:14`), and the free plan
    gates enqueue, not delivery (ADR 0039).

## Future enhancements

Considered and deferred, in rough order of pull:

1. **Advertise dedupe keys.** The enqueue-side half of the idempotency story
   already works; the homepage tells only the delivery-side half.
2. **Per-job retry policy.** `RetryPolicy` is fixed today and the copy says
   so; if built, it gets advertised first.
3. **Priority.** Removed by ADR 0046 (was write-only); revival path is git
   history plus ADR 0028.
4. **Cron schedules.** Removed by ADR 0045; revival path is git history plus
   ADR 0027.

## Known blur

Where the model has two names for one thing, or one name for two things.
Kept so the doc describes the code, not the aspiration. Each item is
refactor-plan material and is not silently fixed.

1. **JobStatus machine defined three times**: the enum (`models.py:50`), the
   SQL view (`0001_schema.sql:260`), and the in-memory transitions
   (`adapters/queue/memory.py`). The SQL carries the load; the other two
   chase it by hand. Softened 2026-08-17: the in-memory backend now clones
   the engine's requeue mechanics and derives `retrying` the way the view
   does, so the definitions agree — but there are still three of them.
2. **"Active" (still owed a delivery) defined three times**: a docstring
   (`jobs/ports/output.py:83`), a frozenset (`queue/memory.py:31`), and a
   string tuple (`persistence/usage.py:14`).
3. **Two `current_tenant` functions** with different fallback logic:
   `web/routes/_shared.py:39` (session, staff falls back to the default
   tenant) and `api/deps.py:53` (bearer token). Same name, different rules.
4. **`TenantId` is a free cast.** It is a `NewType` over `str`; the shape
   check `is_public_tenant_id` exists but is called only by tests, and both
   untrusted construction sites cast without validating.
5. **Hop-count parsing lives in the API adapter** (`adapters/api/jobs.py:156`)
   while the constants live in the domain.
6. **`DeliveryOutcome` and `DeliveryAttempt`** carry nearly identical fields,
   and the disposition-to-JobStatus mapping is hand-written in
   `DeliveryService`.
7. **Sliding-window arithmetic implemented twice**: `limits.py:65` and
   `ratelimit.py:126`.
8. **URL validation in two places**: Pydantic `HttpsUrl` (`api/schemas.py:67`)
   and `assert_safe_url`.
9. **The session is a stringly dict.** There is no `Session` value object;
   claims are re-parsed per key (`adapters/web/session.py`,
   `session_guard.py:72`).
10. **No clock port.** `utcnow()` is a free function; some services accept an
    injected `now`, others call it directly.
11. **Port contracts drift.** `PgQueuerBackend.record_attempt` ignores its
    `status` argument (`pgqueuer_backend.py:72`), and the billing adapters
    accept a `period` the port does not declare (`persistence/billing.py:73`
    vs `ports/output.py:99`).
12. **Architecture tests are narrower than the rules.** The domain-import
    check is a denylist rather than an allowlist, and the output-port check
    covers `adapters/api` but not `adapters/web`, where `web/deps.py:19`
    does import output ports.

## Questions for discussion

1. Dedupe keys: advertise on the homepage, or cut like cron?

Closed 2026-08-17 (ADR 0046): priority deleted; "five attempts by default"
copy fixed to state the fixed policy. Also closed 2026-08-17: the in-memory
backend now clones the engine's requeue mechanics, so replay derives
`retrying` on both backends.
