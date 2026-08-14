# Stafett domain model

Top-down. The landing page is the product contract, so the model starts
there and descends into mechanics; `data-model.md` covers storage and the
ADRs say why. When this doc and an ADR disagree, the ADR wins and this doc
has a bug.

All code anchors relative to `backend/src/stafett/`.

## The product in one model

Three parties, from the landing page
(`adapters/web/templates/landing.html`): **you** (the integrator, any
language), **we** (Stafett), and **the endpoint** (the HTTPS destination,
yours or a third party's).

One central object: a **job is a delivery promise**. Enqueue hands us a
payload owed to a URL; everything the product does is keeping, reporting on,
or refusing that promise. Four concepts cover it:

| Concept | Meaning | Code name |
| --- | --- | --- |
| **Promise** | one accepted enqueue, a payload owed to a URL | `Job` (`domain/jobs/models.py:99`) |
| **Verdict** | what one delivery attempt concluded: delivered, retry, or dead | `CallbackResult` → `DeliveryOutcome` / disposition (`domain/jobs/delivery.py`) |
| **Contract** | which failures deserve a retry, and on what schedule | `RetryPolicy` + `is_retryable` (`delivery.py:28,70`) |
| **Ledger** | every attempt recorded; derived status is read off it | `DeliveryAttempt` + `stafett_job_state` view |

The delivery guarantee is a stance, not a mechanism: when an attempt fails in
a way we cannot verify, we retry rather than risk losing the job
("typically once", at-least-once, ADR 0031). The stable `webhook-id`
(= job id, unchanged across retries) is the compensation: it is the
destination's idempotency key, so identity is part of the contract.

## Use cases (what the homepage promises)

1. **Enqueue.** POST `/enqueue` returns 202 with a job id and a status URL.
   Optional `queue.delay_seconds` defers the first attempt. Creates a
   Promise.
2. **Deliver.** We POST the payload to the named HTTPS URL with your headers
   and a Standard Webhooks signature. A 2xx is the Verdict "delivered".
3. **Retry what deserves it.** Connection failures, timeouts, 429 and 5xx
   back off exponentially (one second, doubling, capped at five minutes).
   Any other response is a rejection and goes straight to the dead-letter
   queue. This is the Contract, and it is two separable ideas: a
   *classification* of failures and a *schedule*.
4. **Nothing disappears.** A job that exhausts its attempts lands in the
   dead-letter queue with every attempt logged. Fix the endpoint, replay,
   and the same Promise gets a fresh retry budget (hence `attempts`
   cumulative vs `cycle_attempts` per cycle, ADR 0021).
5. **Poll status.** GET `/jobs/{id}` reports `queued`, `delivering`,
   `delivered`, `retrying`, or `dead`. Read off the Ledger.
6. **Verify a delivery.** The destination checks the Standard Webhooks HMAC
   and uses `webhook-id` as its idempotency key.

Out of scope by the page's own "when not to use" section: long-running
handlers, active-active multi-region, DAGs, fan-out, orchestration,
latency-sensitive inline paths. A job is a delivery obligation, not work.

## Public lifecycle

```mermaid
stateDiagram-v2
    [*] --> queued: enqueue
    queued --> delivering: worker picks
    delivering --> delivered: 2xx
    delivering --> retrying: retryable failure, budget left
    delivering --> dead: exhausted / non-retryable
    retrying --> delivering: backoff elapsed
    queued --> canceled: DELETE /jobs/id
    dead --> retrying: replay
    delivered --> [*]
    canceled --> [*]
```

`delivered` and `canceled` are terminal. `dead` is terminal except via
explicit replay, and a replayed job derives as `retrying`, not `queued`:
Postgres replay reuses the engine job id, so the surviving log rows keep
`attempts > 0` (the in-memory backend disagrees and shows `queued`; that
discrepancy is "Known blur" item 1).

## Scope decisions (2026-08-14)

The code carries more than the homepage promises. Deliberate calls, made
while modeling:

- **Cancel: kept.** The sixth status, `canceled`, is the integrator
  *withdrawing* the promise before delivery. Unadvertised today; it belongs
  in the story because it is the one lifecycle exit the caller controls.
- **Dedupe keys: kept.** The enqueue-side half of the idempotency story the
  homepage tells only for the delivery side (stable `webhook-id`). Candidate
  for advertising, not cutting.
- **Cron schedules: removed (ADR 0045).** A whole vertical slice with zero
  homepage presence, deleted to shrink the model to what the contract
  promises. pgqueuer's own scheduling stays available as engine
  infrastructure for adapters; it never enters the domain. Revival path:
  git history plus ADR 0027.
- **Priority: deferred.** In code, not on the page, and the page's own
  scope section disclaims orchestration. Weakest claim to existence; not
  part of the model for now.
- **Open item: "five attempts by default".** The page's wording implies a
  per-job configurable policy; `RetryPolicy` is fixed. Either the copy
  over-promises or the roadmap leaked into it. Unresolved.

Everything below is how today's code realizes the model.

## System views (C4)

### Context

```mermaid
flowchart LR
    client["Client app<br/>(any language)"] -->|"POST /jobs, bearer stf_ token"| stafett
    customer["Customer<br/>(browser)"] -->|"magic-link login,<br/>dashboard"| stafett
    subgraph stafett["Stafett"]
        direction TB
        s["hosted HTTP delivery queue"]
    end
    stafett -->|"signed HTTPS POST,<br/>retries, DLQ"| dest["Destination endpoint<br/>(customer's server)"]
    stafett -->|"login emails"| resend["Resend"]
    stafett -->|"traces"| logfire["Logfire"]
    stafett <-->|"all state"| pg[("PostgreSQL")]
```

### Containers

One image, two processes, one database (ADR 0033: shared Postgres only).

```mermaid
flowchart TB
    subgraph image["deploy/Dockerfile image"]
        api["API + control plane<br/>gunicorn stafett.app:app<br/>(app.py:505)"]
        worker["Delivery worker<br/>pgq run → worker_factory<br/>(adapters/queue/pgqueuer_worker.py:101)"]
    end
    api -->|"enqueue: ledger row + queue row"| pg[("PostgreSQL<br/>pgqueuer_* + stafett_*")]
    worker -->|"dequeue, POST, log attempt"| pg
    pg -.->|"LISTEN/NOTIFY stafett_jobs"| api
    api -->|"SSE"| browser["dashboard"]
    worker -->|"HTTPS + Standard Webhooks HMAC"| dest["destination"]
```

The API process never delivers and the worker process never serves HTTP. They
share nothing but Postgres; the queue table is the only coordination point
(ADR 0009, ADR 0036). `memory_app` (`app.py:511`) runs the same FastAPI app on
in-memory fakes. It has no Postgres and no worker, so it accepts jobs but
never delivers them. It exists for previews and demos.

### Components (backend)

Hexagonal (ADR 0007): domain modules in the middle, ports at the edge,
adapters outside. `domain/jobs` is the shared kernel: every other domain
module imports from it (except `email`, which imports nothing), and nothing
imports back.

```mermaid
flowchart TB
    subgraph adapters_in["driving adapters"]
        apiA["adapters/api<br/>JSON, bearer auth"]
        webA["adapters/web<br/>server-rendered control plane, sessions"]
        workerA["adapters/queue/pgqueuer_worker<br/>delivery loop"]
    end
    subgraph domain["domain/"]
        jobs["jobs (kernel)<br/>Job, EnqueueJob, JobStatus,<br/>DeliveryService, RetryPolicy,<br/>url_safety, headers, limits"]
        accounts["accounts"] --> jobs
        auth["auth"] --> jobs
        billing["billing"] --> jobs
        ratelimit["ratelimit"] --> auth
        email["email"]
        accounts --> email
        accounts --> auth
    end
    subgraph adapters_out["driven adapters"]
        pgA["adapters/persistence (Postgres)"]
        qA["adapters/queue (pgqueuer / in-memory)"]
        httpA["adapters/http (httpx2 callbacks, signing)"]
        emailA["adapters/email (Resend / local)"]
    end
    adapters_in --> domain
    domain -.->|ports| adapters_out
```

Every output port has a Postgres implementation and an in-memory one. The
composition roots are `create_app()` (`app.py:158`, in-memory) and
`production_lifespan()` (`app.py:439`, Postgres). `tests/test_architecture.py`
enforces the direction: domain imports no adapters or frameworks, and
`adapters/api` touches input ports only.

## Principals: who acts

| Principal | Identity | Credential | Acts as tenant |
| --- | --- | --- | --- |
| API client | machine | `ApiToken` (`stf_…`), digest-stored | the token's tenant (`adapters/api/deps.py:53`) |
| Customer | `Account` (email) | magic-link `LoginToken` (`stl_…`), then session cookie | the account's one tenant |
| Staff operator | operator password | session with `is_staff` | `DEFAULT_TENANT_ID` (`adapters/web/routes/_shared.py:39`) |
| Destination | third party | none (receive-only) | sees `stafett-tenant` header only (ADR 0035) |

One account owns exactly one tenant (`domain/accounts.py:64`). A tenant is the
unit of isolation, quota, billing, and abuse attribution. "Tenant" is the
system's word and "account" is the human's login; never use one for the other.

## Ubiquitous language

The job side (write path, `domain/jobs/models.py`):

- **Job**: the Promise. One accepted enqueue, a payload owed to a URL. The
  write-side aggregate (`models.py:99`). Its `status` and `attempts` are
  *derived*, never stored by us (ADR 0036; see data-model.md).
- **EnqueueJob**: the command that creates a Job (`models.py:81`).
- **Envelope**: the serialized HTTP request as stored in the queue payload
  (`adapters/queue/envelope.py:29`). An adapter concept, not a domain one.
- **Delivery attempt**: one outbound HTTPS POST. `DeliveryAttempt`
  (`delivery.py:59`) is the Ledger row, `DeliveryOutcome` (`delivery.py:44`)
  is what one attempt produced, and `CallbackResult` (`delivery.py:11`) is
  what the transport returned.
- **Disposition**: the Verdict, `delivered / retry / dead` (`delivery.py:21`).
  Distinct from JobStatus, which is the per-job view.
- **Replay**: an operator re-enqueues a dead job. `attempts` keeps climbing
  across replays; `cycle_attempts` resets and feeds the retry budget
  (`models.py:110,115`, ADR 0021).

The account side:

- **Account**: email login owning one tenant. Deletion is soft, and
  `sessions_valid_from` is the sign-out-everywhere stamp
  (`domain/accounts.py:64`).
- **ApiToken** (`stf_`) is the machine bearer credential; **LoginToken**
  (`stl_`) is the one-shot magic link. Both are stored as digests with a
  prefix kept for display, so a leaked value is identifiable. The session
  cookie and CSRF token are web-adapter concerns, not domain objects.

There are two rate limiters on purpose, and they limit different subjects:

| | keyed by | vocabulary | anchor |
| --- | --- | --- | --- |
| enqueue admission | tenant | `EnqueueLimits`, `RecentEnqueues` | `domain/jobs/limits.py` |
| auth throttling | subject digest (email/IP) | `AttemptLimit`, `AttemptScope` | `domain/ratelimit.py` |

Deferred concepts (see Scope decisions): per-job priority exists in code but
is outside the core model for now.

## State machine details

The lifecycle diagram above is the model. Implementation notes:

The enum is `domain/jobs/models.py:50`. The authoritative derivation is the
SQL view `stafett_job_state` (`migrations/0001_schema.sql:260`, precedence
table in data-model.md), and the in-memory backend mirrors it
(`adapters/queue/memory.py`). That makes three definitions of one machine;
see "Known blur".

Per-attempt: `DeliveryService.deliver` (`domain/jobs/service.py:116`) turns a
`CallbackResult` into a disposition via `RetryPolicy` and `is_retryable`
(`delivery.py:28,70`): 2xx → `delivered`; retryable and `cycle_attempts <
max` → `retry` with exponential backoff; else → `dead` (ADR 0012).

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
   flagged below as having no domain owner.
10. **Money is integer cents** (`domain/billing.py:14`), and the free plan
    gates enqueue, not delivery (ADR 0039).

## Known blur

Where the model has two names for one thing, or one name for two things. Kept
here so the doc describes the code, not the aspiration. Each item is
refactor-plan material and is not silently fixed.

1. **JobStatus machine defined three times**: the enum (`models.py:50`), the
   SQL view (`0001_schema.sql:260`), and the in-memory transitions
   (`adapters/queue/memory.py`). The SQL carries the load; the other two
   chase it by hand.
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
