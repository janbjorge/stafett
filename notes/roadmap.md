# Stafett roadmap

**Status:** Phase 2 + Phase 3 (minus OTel) + Phase 4 dashboard done.
Public site + control-plane UI polish done (Aug 2026).
In-memory preview live on Fly. Aug 2026.
**Infra:** local Docker Compose; reference / demo deploy on **Fly.io** (preview
live at `https://stafett.dev`, no Postgres yet).
**Source of truth for product direction:** ADR 0024. The older product brief
remains research context but its self-host-first thesis is superseded.

---

## Session handoff

Rolling state for whoever (human or agent) picks this up next. Update this
section at the end of a working session; keep it short and factual.

**Last updated:** 2026-09-04

**Just landed (2026-09-04):** ADR 0049 — Polar is the billing provider;
Stafett still owns entitlement. Named Polar (hosted redirect, wallets on
their page, MoR for a Norwegian operator) without wiring checkout or a
SDK. `PaymentProvider` + `Entitlement` in `domain/billing.py`;
`apply_entitlement` on both billing repositories; opaque
`provider_customer_id` / `provider_subscription_id` on
`stafett_tenant_billing`. Domain import-guard now refuses `polar` /
`polar_sdk`. No Upgrade button, no Polar env vars, no webhook route —
those stay issue #26. Do not ingest our meter into Polar.

**Next action:** attach the `app.stafett.dev` certificate and DNS
(`docs/deployment.md` §5), then prep gates 5-6 so they can land the same day
Postgres does
(worker Machine config, smoke script), then attach Fly Postgres (gate 4,
listener on a direct non-pooled DSN). Postgres is deliberately deferred:
it starts costing money the moment it exists, so it goes in last, right
before the production smoke. Customer sign-up (below) only becomes real on
that Postgres: accounts in the in-memory preview die with the process, so
do not advertise sign-up until gate 4 lands. Verify the Resend sending
domain at the same time. Polar org can wait until accounts persist; Starter
is $0/month until someone actually pays.

**Before that (2026-09-03):** ADR 0048 — live regions do not animate, and the
fragments' polling interval is a backstop rather than the refresh. Dropped
`transition:true` from the four self-refetching table bodies, moved their
`hx-trigger` into `macros.live_trigger` (60s alongside the SSE event where a
listener backs the feed, 10s where none does), taught `_fragment` to pass
`url_for_events` so a refetch stops rewriting its own trigger back to the fast
poll, and made the freshness tick skip hidden tabs and unchanged strings. Two
tests in `test_web.py` hold it; both were checked red before the fix.

**Open from that work:** nothing detects a silently dead SSE stream, so the 60s
backstop is doing that job by brute force — `htmx:sseError` or a heartbeat would
retire it. Nothing in the stylesheet or templates honours
`prefers-reduced-motion`. The 1.5MB `swagger-ui-bundle.js` on `/api-docs` is
still the largest single main-thread task in the product and is deliberately
left alone. None of the above was profiled; the case for it is what the View
Transition API is documented to do, not a measurement.

**Before that (2026-08-27):** ADR 0047 — three origins, two deployables.
`stafett.dev` (site), `app.stafett.dev` (control plane, at its **root** — the
`/app` prefix is gone), `api.stafett.dev` (job API + `/openapi.json` +
`/api-docs`). The web service serves the first two from one process, split on
`Host` (`adapters/web/hosts.py`); the API service is `deploy/fly.api.toml`,
which also carries the delivery-worker process group. `create_app()` is gone:
`build_services()` returns a `Services` and the three `create_*_app` factories
consume it, with `open_production_services()` plus one thin lifespan per
service. `STAFETT_PUBLIC_BASE_URL` split into `STAFETT_{APP,SITE,API}_BASE_URL`.
The public site dropped `SessionMiddleware` entirely, so `stafett.dev` now
issues no cookie at all. Cross-origin links go through the `site_url` /
`app_url` / `api_url` template globals. `docs/configuration.md` was written
(it was an empty stub).

**Not yet done, deliberately:** the preview still serves all three hostnames
from the one `stafett` Machine, because two Machines cannot share in-process
state — a token minted in the dashboard has to be the same object the API
authenticates against. `deploy/fly.api.toml` ships ready but undeployed. At the
Postgres cutover: drop `STAFETT_API_BASE_URL` from `deploy/fly.toml`'s `[env]`,
move the `api.stafett.dev` certificate to `stafett-api`, and add the second
`flyctl deploy` step to CI. No `fly certs` / DNS work has been run for
`app.stafett.dev` yet; the recipe is in `docs/deployment.md` §5.

**Before that (2026-08-17):** ADR 0046 — per-job priority removed
(`queue.priority`, the `MIN/MAX_PRIORITY` band, the engine pass-through; the
scout confirmed it was write-only: nothing read it back and replay already
dropped it). The in-memory backend claims FIFO now. The `queue` object is
down to `delay_seconds` + `dedupe_key`. Copy no longer says retry policy is
configurable ("five attempts by default" → "five attempts").
`notes/domain-model.md` was also reshaped into the RPP-style design doc
(participants → use-case tables → lifecycle triggers → decisions →
questions) and all notes diagrams are ASCII, no mermaid. Historical entries
below that mention priority are records of their time, not current state.
Same day: the in-memory backend now clones the engine's requeue mechanics —
retry and replay store `queued` (retry with a backoff `execute_after`) and
`retrying` is derived at read time like `stafett_job_state`, so both
backends report the same status for the same history and `acquire_due` can
reclaim retries. Closes the replay half of known-blur 1.

**Before that (2026-08-14):** ADR 0045 — cron schedules removed to shrink the
model to the homepage contract (`domain/schedules/`, `/schedules` API,
`/app/schedules` UI, `stafett_schedules` table, minute ticker: all gone;
per-job `delay_seconds` stays). New `notes/domain-model.md` models the
product top-down as a delivery promise. Historical entries below that
describe cron behaviour are records of their time, not current state.

**Issue tracker:** GitHub Issues is the tracker as of 2026-08-11 (see
AGENTS.md "Issue tracking"). A beta-gap audit of the code, ADRs, and notes
landed as issues #5-#29 across three milestones: `beta` (#5-14, the MVP gates
plus must-fixes like the false "never stored" copy and the ungated CI deploy),
`beta-hardening` (#15-24), `paid-ga` (#25-29). Views: the "Stafett — beta
launch" project, https://github.com/users/janbjorge/projects/1. New gaps get
an issue, not a bullet here.

**Just landed:** ADR 0044 — observability is Logfire, in both processes, and
it carries no customer data. `adapters/observability.py` is gated on
`LOGFIRE_TOKEN`, so tests, `create_app()`, a laptop and the in-memory preview
stay silent and pay nothing. pgqueuer 1.3 ships its own Logfire tracing
adapter (`set_tracing_class(LogfireTracing())`), which writes trace context
into the job's headers on enqueue and attaches it on dequeue: that is what
finally joins `POST /enqueue` in the API to the delivery attempt in the
worker. FastAPI instrumentation drops endpoint arguments wholesale (they are
the destination, the forward headers and the payload) and excludes
`/login/verify`, whose query string is a live login token. httpx is
deliberately **not** instrumented: measured, it injects `traceparent` into
every delivery — our trace ids, sent to a customer-chosen endpoint — and it
records the destination URL with query string in an attribute Logfire's
scrubbing is documented never to touch. Nothing replaces it: the delivery path
has no telemetry code at all, so a trace shows pgqueuer's `Processing job`
span and its duration, and the attempt history stays the record of what
actually happened. Known gap, written up in the ADR — pgqueuer catches
`RetryRequested` inside its own span (`core/qm.py:494`), so a failed delivery
looks like a successful one in a trace; closing it means `record_exception`
in the worker entrypoint, which holds the classified outcome. asyncpg is
instrumented with parameters off. Six tests in `tests/test_observability.py`,
ruff/mypy clean. Supersedes the "OpenTelemetry
deferred" line in Phase 3.

**Before that:** AGENTS.md compliance pass, part 2 — a full docstring audit
against the style rule ("no docstrings unless they carry the *why*"). Every
docstring in `domain/` and `adapters/` was catalogued and judged KEEP (ADR
references, concurrency traps, security invariants, `Protocol` contracts) or
CUT (restates the class/field/method name, or the one-line body right below
it). ~110 pure-restatement docstrings removed across 41 files; every
ADR-referencing, trap-explaining, or contract-defining docstring was left
alone. No behavior change; ruff/mypy clean across the repo, 639 tests green
(587 in-memory + 52 Postgres).

**Before that:** AGENTS.md compliance pass, part 1. Audited the backend
against every checkable House Rule and Style rule; almost everything was
already compliant (domain purity, all five delivery-path test categories,
directory layout, single-migration-file rule, tenant/session boundary).
Fixed the two real gaps: 12 SQL string literals across
`adapters/persistence/{jobs,accounts,schema,auth_attempts}.py` that weren't
triple-quoted, and the logging pattern in `adapters/web/{routes,
session_guard}.py` — structured context now goes through `extra={}` instead
of string interpolation, and the one exception-swallowing handler
(`session_guard.py`) uses `_log.exception()` instead of
`_log.warning(..., exc_info=True)`. `LoggingEmailSender`'s multi-line
dev-only log line is a deliberate exception (the log line *is* the
human-readable output the tool exists to produce) and was left as-is.

**Before that:** ADRs 0041 + 0042 — the OWASP cheat sheets are normative
for authentication, and the session/rate-limit hardening that closed the gaps
they found. Session cookie is `Secure` + `__Host-` (derived from
`STAFETT_PUBLIC_BASE_URL`, which must now be https outside loopback); idle 30
min and absolute 12 h enforced by `SessionFreshnessMiddleware`; logout stamps
`stafett_accounts.sessions_valid_from`, so a copied cookie dies everywhere.
`stafett_auth_attempts` bounds guessing per client address (password 10/15min,
link requests 10/h, redemptions 30/15min), fails closed, and stores a digest
rather than an address. Consumed login tokens are swept. New executable guards
in `tests/test_security_invariants.py`; cross-tenant matrices in
`test_tenant_isolation.py` and `test_tenant_isolation_pg.py`; negative-auth
matrix in `test_login_negative.py`. CI job `auth-coverage` holds the four
auth-deciding files at 100%. Everyone is logged out once by the cookie rename.

**Before that:** ADR 0039 — usage meter and the enqueue billing gate.
`stafett_tenant_usage` counts attempts and delivered bytes per tenant per
UTC month (surrogate id, unique on `(tenant_id, period)`, which is what the
meter's `ON CONFLICT` targets); `stafett_tenant_billing` holds plan, status,
and `balance_cents`, both read in one round trip by
`BillingQueries.state`. The worker's `DeliveryService` takes a
`UsageMeterPort` and upserts one row per attempt with the bytes the
transport actually sent. `BillingGatedJobService` refuses enqueue at the
free cap (429) or past due (402), inside `LimitedJobService` so the cheap
counters run first. `/app/profile` renders the same snapshot the gate reads.
No payment provider: nothing writes plan or balance yet. Two known holes,
both in the ADR — cron fires bypass the gate, and infra-caused attempts are
still metered.

**Before that:** ADR 0037 — passwordless customer login and an email
provider port. `EmailSender` in `domain/email.py`, Resend adapter over
`httpx2` in `adapters/email/`, swap point is `app.build_email_sender`.
`stafett_accounts` + `stafett_login_tokens`; one email owns one tenant, and
the tenant is minted on first redeem, so an unverified address never owns
one. Links are `stl_` secrets stored as SHA-256 digests, 15-minute TTL,
single use via `UPDATE … WHERE consumed_at IS NULL`, one per address per
minute. Link origin comes from `STAFETT_PUBLIC_BASE_URL`, never the request
Host. `current_tenant(request)` now reads the signed session, so the
dashboard is genuinely per-tenant; the operator password stays as staff
access on the default tenant.

**Before that:** Road to MVP gate: 2 MiB whole-request cap (ADR 0011).
`RequestSizeLimitMiddleware` in `adapters/web/security.py`, outermost on
both apps. Declared `Content-Length` over the cap is refused unread; chunked
or lying bodies are counted mid-stream and cut off. The mid-stream signal is
an `HTTPException(413)` subclass because FastAPI's body-read block converts
any other exception from `receive` into a generic 400. The 1 MiB `payload`
contract (422) is unchanged and tested to still win under the clip.

**Before that:** ADR 0033 — one shared Postgres for every tier. The
dedicated-Postgres-per-paying-customer model (ADR 0004 paid tier) is
scrapped; soft tenancy (tenant_id + scoped tokens + admission control, RLS
later) carries isolation for everyone, and paid differentiates on quotas
and features. ADR 0017's provision-a-dedicated-deploy billing step is
obsolete; rewrite when billing is built. MVP gates unchanged.

**Before that:** ADR 0032 — delivery hop counting. Every outbound POST
carries `stafett-hops: <depth>`; `POST /enqueue` reads it (forwarded by
handlers that enqueue follow-ups), rejects depth > 3 with 422 "delivery
chain too deep". Forward-header names may not start `stafett-` or
`webhook-` (422, spoof guard). `stafett_jobs.hop` column added with an
idempotent ALTER catch-up. Detection needs the handler to forward the
header; fresh unheadered enqueues start at 0 by design.

**Before that:** ADR 0031 — delivery contract copy leads with "typically
once": ambiguous attempts (timeout, dropped connection) are retried rather
than dropped, duplicates possible, "at-least-once" kept in parentheses and
never dropped from delivery descriptions. Semantics unchanged (ADR 0012).
Applied to landing/about/job-detail copy, OpenAPI descriptions, public docs,
and the AGENTS.md rule. Never claim exactly-once.

**Before that:** Enqueue admission control (ADR 0030, Road to MVP gate 2).
`LimitedJobService` decorates the job service on the API path only:
per-tenant rate limit (count of `stafett_jobs.created_at` in the last
minute) and backlog cap (count of queued/delivering/retrying). Over limit is
`429`; rate-limited responses carry `Retry-After` computed from the oldest
job in the window. Cron fires bypass it — `ScheduleService` is wired to the
unlimited service, so a throttled tick can never silently drop occurrences.
Knobs: `STAFETT_ENQUEUE_RATE_PER_MINUTE` (60) and
`STAFETT_MAX_ACTIVE_JOBS_PER_TENANT` (1000); always on for Postgres deploys,
on with defaults for the public in-memory preview, off for bare
`create_app()` tests. Checks are read-then-insert, so concurrent enqueues
can overshoot by a few — protective limits, not billing. Existing indexes
`(tenant_id, created_at)` / `(tenant_id, status)` bound both counts; no
schema change.

**Before that:** ADR 0030 — queue backend stays pgqueuer on Postgres; Redis
(Fly/Upstash) evaluated and rejected. Fairness in two layers: admission
control now (rate limits + backlog cap), dispatch fairness via an upstream
pgqueuer fairness key before the public free tier opens. Dispatch fairness
does **not** gate the MVP deploy.

**Before that:** Public site + control-plane UI polish — done for now.
Shared public header (landing / About / Quickstart / API reference / OpenAPI);
centered docs; consistent public titles; operator-only `/app` sidebar; Schedules
form left-aligned with compact UTC cron presets. No further UI work planned
until after rate limits / Postgres-backed deploy.

**Before that:** Public docs detail pass (Quickstart + API reference only;
nav unchanged). Token minting, third-party `headers` example, Standard
Webhooks verify snippet, concrete retry/timeout defaults, URL safety,
DLQ/replay (control-plane only), and SSE browser-auth note. Deploy /
troubleshoot / empty tutorials stay unpublished.

**Before that:** Local CI gate via the `pre-commit` package
(`.pre-commit-config.yaml` mirrors `.github/workflows/ci.yml` with local
`uv run` hooks). Install once: `uv run pre-commit install` from `backend/`.
Skip with `SKIP=…` or `--no-verify`.

**Before that:** Pre-alpha schema is a single editable
`backend/migrations/0001_schema.sql` (no numbered migration log). Edit in
place; wipe local DB when shape changes are awkward. Documented in AGENTS.md.

**Before that:** Getting-started tip for following a job with curl SSE
(`-N` + `Accept: text/event-stream`), linking to the API reference section.

**Before that:** ADR 0029 — destination field is `url`, not `callback_url`.
Public enqueue/schedule JSON, domain models, persistence columns, and
control-plane form use `url`. Landing/docs pitch is "give us a job, we push
it to the endpoint you want" (own app or third-party API via `headers`
auth). Breaking while pre-alpha; no dual-read of `callback_url`.

**Before that:** ADR 0028 — nest queue policy under `queue` on
`POST /enqueue` and `/schedules` (`queue.delay_seconds` /
`queue.priority` / `queue.dedupe_key`). Destination and payload stay
top-level; domain commands remain flat. Flat knobs return `422`
(`extra="forbid"`).

**Before that:** `DELETE /jobs/{id}` best-effort cancel. Queued jobs become
`canceled` and are removed from pgqueuer; delivering / retrying / terminal
jobs are left alone (204 still).

**Before that (committed `4fc63c7`, on `origin/main`):** Phase 3 scheduling
(minus OTel). Delayed delivery proven (memory + Postgres ETA assert without
draining undued rows). Enqueue accepts `priority` (-100..100) and `dedupe_key`
(409 on conflict). Cron → HTTP via ADR 0027: `stafett_schedules`,
`ScheduleService`, minute ticker `stafett.tick_schedules`, REST `/schedules`,
control plane `/app/schedules`. Footgun docs filled (pgbouncer listener +
concrete autovacuum). OpenTelemetry stays deferred.

**Earlier (committed `a1265ba`, deployed to Fly):** the OpenAPI explorer is
ours now (ADR 0025). FastAPI's Swagger page pulls the bundle from a CDN and
inlines its boot call, so the strict CSP blanked it: `/api-docs` is a template
with `swagger-ui-dist` 5.29.0 vendored beside htmx and the boot call in
`static/api-docs.js`, `docs_url` is off, and `/health` is out of the schema.
Three CSP/caching bugs it exposed are fixed in the same ADR. Static URLs carry a
content digest instead of `?v=<package version>`, which never moved across
deploys and so froze edited assets behind a year-long `immutable`. Rendered HTML
defaults to `no-store` in `SecurityHeadersMiddleware` rather than per route,
which is how the explorer shipped cacheable in the first place. And htmx's
injected indicator `<style>` is off via `<meta name="htmx-config">` — site.css
already had those rules. There is a favicon.

**Fly deploy prep:** live preview at `https://stafett.dev` now runs
`memory_app` (landing + docs + control plane + token-gated API) on one
auto-stopping 256 MB Machine. State is in-process only — auto-stop wipes
jobs/tokens, and there is still no delivery worker. Operator secrets are set
on Fly. Postgres/worker remain blocked on rate limits (SSRF is done).

**Before that:** a fidelity pass over the dashboard against the design reference.
The overview's recent-jobs table is back to the design's five columns with a bare
attempt count (the ledger keeps Created, the attempt budget, and the view link);
the sparkline fades older buckets by opacity instead of drawing every bar at one
weight; the delivery log no longer repeats a transport error in both the HTTP and
Response columns; and the DLQ's wrapping form no longer eats the main column's
28px rhythm. Inter is now fetched from Google Fonts (ADR 0023) — without it the
design's 850 display weight silently fell back to the system face, which was the
bulk of the visual mismatch.

**Decision:** ADR 0009 chose **A: pgqueuer owns the loop**. The
`stafett.deliver` input adapter calls `DeliveryService.deliver`; customers still
consume via outbound HTTP callbacks and run no connected worker. ADR 0010:
resources via context managers, never call-site `try/finally`. ADR 0012–0016:
delivery outcomes/retries, testcontainers Postgres, httpx2, orjson, Standard
Webhooks HMAC via official `standardwebhooks` (sign orjson body bytes, not
`json=`). ADR 0027: Stafett-owned cron schedules + minute ticker enqueue jobs.

**Done and proven:** in-memory and Postgres/pgqueuer
`enqueue → deliver → status` slices. Selective retries cover transport failures,
timeouts, 429, and 5xx; exponential backoff is globally configured; exhausted
or non-retryable jobs become `dead`; each attempt records status, latency, and a
truncated response. Outbound callbacks carry Standard Webhooks
`webhook-id`/`webhook-timestamp`/`webhook-signature` (job UUID stable across
retries); golden vector + live verify tests green. Stafett owns job/DLQ/attempt
state while pgqueuer owns queue mechanics and re-queue timing (ADR 0012).
HTTPS-only callbacks; worker httpx2 timeouts default 30s total / 5s connect.
Unit suite plus Postgres integration via testcontainers (session container +
per-test template DB), Ruff, and strict mypy green; test warnings are fatal.
JSON encode/decode via orjson codecs. Delayed delivery, priority/dedupe, and
cron → HTTP (Phase 3 minus OTel) are green.

**DLQ replay (Phase 2 exit, done):** the DLQ is pgqueuer's own `failed` hold
(`on_failure="hold"`), which keeps the request with the job, and replay is
`requeue_jobs()`. Numbering stays monotonic because the count an operator sees is
taken from the append-only `pgqueuer_log` (`Job.attempts`) — a replay extends
history rather than overwriting it. The retry *budget* is per-cycle
(`Job.cycle_attempts`) and comes from the engine's own row counter, which requeue
resets, so a replayed job gets a fresh set of retries rather than dying on its
first attempt (ADR 0036, superseding the `attempt_offset` scheme of ADR 0021).

**Control plane (Phase 4, done):** server-rendered dashboard at `/app` —
overview (metrics, sparkline, endpoint health, recent jobs), jobs ledger with
status chips / search / paging, job detail with delivery log, dead-letter queue
with single and bulk replay, API-token management with one-time secret reveal,
and cron schedules create/list/delete. Jinja2 + vendored htmx 2, no build step
and no script CDN: the CSP is `default-src 'self'` with `frame-ancestors 'none'`
and zero inline script/style — bar heights are CSS classes precisely because
`style-src 'self'` also governs style attributes. The lone off-origin fetch is
the Inter webfont from Google Fonts, which the design's 850 display weight
requires (ADR 0023). Live updates arrive over SSE at `/events/jobs`:
a Postgres trigger emits `pg_notify` (identifiers and status only, never
payloads or URLs), one direct non-pooled `LISTEN` connection feeds a
`JobEventBroker`, and that fans out to a bounded queue per browser.
Filter-independent regions (metric strip, DLQ badge, freshness) are pushed as
rendered HTML; the jobs and DLQ tables can't be pushed blind — the server does
not know each client's filter — so they refetch their own fragment on the
signal. `/docs` renders the repository Markdown, which means the interactive
OpenAPI explorer moved to `/api-docs`.

**Auth:** operator login via Starlette `SessionMiddleware` (itsdangerous, no
hand-rolled crypto) with a session CSRF token on every POST, plus API bearer
tokens (`stf_` prefix, only the SHA-256 digest stored, revocable,
`last_used_at` stamped). Enforcement on `/enqueue` and `/jobs/{id}`
is decided by the composition root: on for every Postgres
deployment, off for the fully in-memory `create_app()` used by tests and demos.
Requires `STAFETT_OPERATOR_PASSWORD` **and** `STAFETT_SESSION_SECRET` — config
rejects one without the other, and the secret must be identical across gunicorn
workers.

**Open (deferred):** rate limits; pgqueuer's Prometheus router (queue depth,
which traces do not give); `worker_factory` / `production_lifespan` still
lightly covered. Dark mode is
explicitly out of scope for the dashboard.

**Repo:** tip on `main` includes SSRF blocklist and job cancel; rate limits
still open.

---

## Road to MVP

MVP = the Postgres-backed deploy on Fly serving real enqueue -> deliver ->
status for invited users. Ordered; each item unblocks the next. Anything not
listed here does not gate the MVP.

1. [x] ADR 0030: queue backend stays pgqueuer; fairness plan fixed
2. [x] Rate limits on `/enqueue` (per token / tenant) + per-tenant backlog
       cap (429 over cap) — one change, same enqueue path
3. [x] 2 MiB whole-request cap in app middleware (ADR 0011; Fly Proxy has no
       body-size knob)
4. [ ] Fly Postgres attached; **listener on a direct non-pooled DSN**.
       Deliberately last-possible: the moment it exists it costs money, so it
       waits until gates 5-6 are ready to run right behind it
5. [ ] Delivery worker (`pgq run`) running on Fly beside the API
6. [ ] Production smoke: enqueue -> deliver -> status, retry -> DLQ ->
       replay, against the live deploy

Explicitly **not** MVP gates: dispatch fairness (pgqueuer fairness key,
needed before public free tier per ADR 0004/0030), OpenTelemetry, examples
and tutorials (Phase 5), billing, name spelling test.

---

## Current state

- Product thesis, cut-list, and competitive map: done
- Repo layout + empty modules: done
- Docs: hosted quickstart + API reference + troubleshooting footguns filled
- Phase 0–2: done; Phase 3 (minus OTel): done; Phase 4 dashboard: done
- Public site + control-plane UI polish: done (header nav, centered docs,
  operator-only `/app`, Schedules form + cron presets)
- Name: pending spelling test (parallel, not blocking)

## Architecture decisions (see notes/decisions/)

- **0003** — API/domain never import pgqueuer; access via a `QueueBackend` port
  (`PgQueuerBackend` prod, `InMemoryBackend` tests/demo).
- **0004** — Tiers: free = one shared Postgres (soft tenancy, `tenant_id` on every
  job); paid = dedicated Postgres + Stafett per customer. Build slice
  single-tenant first but put `tenant_id` on jobs from the start.
- **0005** — `InMemoryBackend` is tests/demo only, not the free tier.
- **0006** — Queries/Services: thin endpoints → services (unit of work) →
  queries on a `Connection`. Pydantic only at the API edge; dataclasses inside.
- **0007** — Hexagonal: `domain/` (pure) vs `adapters/` (fastapi/httpx2/pgqueuer).
  Import-guard test keeps the core clean. pgqueuer worker = input adapter.
- **0008** — Domain ids are `NewType` (`JobId`, `TenantId`); mypy blocks mixing
  a raw `str`/`uuid` or swapping the two. Generate via `new_job_id()`.
- **0009** — pgqueuer owns the production delivery loop; its input adapter calls
  the domain delivery service. Customer consumption remains HTTP push.
- **0010** — Resources are managed with context managers (`async with` /
  `AsyncExitStack`), never call-site `try/finally`; wrap CM-less resources once.
- **0011** — Layered request size limits: app caps `payload` at 1 MiB (+ URL /
  header caps); edge (nginx/Fly) clips whole body at 2 MiB. Wire the edge cap at
  Fly setup (Phase 4).
- **0012** — Delivery outcomes: domain classifies delivered/retry/dead, adapter
  raises pgqueuer `RetryRequested`; selective retry (transport/timeout/429/5xx),
  global backoff, `dead` = DLQ, per-attempt log.
- **0013** — Postgres tests via testcontainers (session container + per-test
  template clone); Docker daemon required, no external-DSN escape hatch.
- **0014** — `httpx2` (Pydantic's maintained httpx fork) everywhere; `httpx`
  dropped. TLS now uses the system trust store; test warnings are fatal.
- **0015** — `orjson` for all Stafett-owned JSON encode/decode (payload size
  check + persistence); no stdlib `json.loads`/`dumps` on those paths.
- **0016** — Standard Webhooks HMAC via official `standardwebhooks`; sign
  orjson body bytes; `webhook-id` = job UUID (stable across retries).
- **0018** — Control plane is server-rendered Jinja2 + vendored htmx inside
  `adapters/web/` (not a pgqueuer fork, not an SPA); no build step, strict CSP
  with no inline style or script; read projections behind a `JobReadPort`.
- **0020** — Live updates originate in Postgres: `pg_notify` trigger → one
  direct non-pooled `LISTEN` → broker fan-out → SSE. Filter-independent regions
  are pushed as HTML; filter-dependent tables refetch their own fragment.
- **0021** — Superseded by 0036. Replay used `attempt_offset` to keep log
  attempt numbers absolute while the retry budget stayed per-cycle.
- **0022** — Operator session via Starlette `SessionMiddleware` + CSRF; `stf_`
  API tokens stored as SHA-256 digests. Bearer enforcement is decided by the
  composition root — on for Postgres, off for the in-memory app.
- **0023** — Inter is fetched from Google Fonts, widening the CSP by exactly two
  origins, because the design's 850 display weight has no local substitute.
  Supersedes 0018's no-webfont stance; nothing executable moves off-origin.
- **0024** — Product thesis: Stafett is the hosted relay customers pay us to
  operate, not a self-hosted queue. Public copy and docs lead with that; scope
  and billing (ADR 0004/0017) are unchanged.
- **0025** — The OpenAPI explorer is a first-party page: `swagger-ui` vendored
  like htmx, boot call in `static/api-docs.js`, `docs_url` off, so the strict
  CSP needs no CDN or inline-script exception. Static URLs are content-hashed
  (not version-stamped) so `immutable` caching is honest, and rendered HTML
  defaults to `no-store`. Do not re-enable `docs_url`.
- **0026** — Source is **proprietary and confidential, all rights reserved** —
  not MIT, and never to be open-sourced. `LICENSE` grants nothing; an
  unauthorized copy is stolen. Public OpenAPI advertises `Proprietary`.
  Supersedes the "core stays MIT" framing in ADR 0017 and the strategy notes.
- **0027** — Cron → HTTP: Stafett owns `stafett_schedules`; a single pgqueuer
  minute ticker (`stafett.tick_schedules`) enqueues ordinary delivery jobs.
  Not decorator-per-schedule. REST + `/app/schedules` UI.
- **0028** — Nest queue policy under `queue` on enqueue/schedules; keep
  destination (`url`) and payload top-level.
- **0029** — Public destination field is `url` (not `callback_url`); copy leads
  with push-to-any-HTTPS-destination, including third-party APIs via `headers`.
- **0030** — Queue backend stays pgqueuer on Postgres; Redis rejected.
  Fairness: admission control (rate limits + per-tenant backlog cap) gates
  MVP; dispatch fairness via upstream pgqueuer fairness key gates the public
  free tier only.
- **0031** — Delivery copy leads with "typically once, retried when an
  attempt cannot be verified"; semantics stay at-least-once (ADR 0012) and
  exactly-once is never claimed.
- **0032** — Hop counting blocks circular enqueue chains: `stafett-hops`
  on every delivery, +1 per handler enqueue that forwards it, depth > 3
  rejected. `stafett-*` / `webhook-*` reserved in forward headers.
- **0033** — One shared Postgres for every tier; the dedicated-Postgres-per-
  paying-customer tier (ADR 0004) is scrapped. Paid differentiates on quotas
  and features, not infrastructure. RLS planned before paid tenants onboard.
- **0038** — The Postgres wiki's "Don't Do This" list is normative for
  Stafett-owned SQL (`text` not `varchar(n)`, `timestamptz` not `timestamp`,
  identity not `serial`, `NOT EXISTS` not `NOT IN`, half-open ranges not
  `BETWEEN`). The vendored pgqueuer half is exempt. Review checklist, not CI.
- **0040** — A primary key is one column, never a tuple: client-generated
  `UUID` (ADR 0008) or `BIGINT GENERATED ALWAYS AS IDENTITY`. Natural
  uniqueness is a named `UNIQUE` constraint instead. Single-column natural
  keys (`stafett_tenant_billing.tenant_id`) stay legal.
- **0049** — Polar is the payment provider; Stafett owns entitlement and the
  meter. Hosted Polar checkout (redirect, not embed). Opaque `provider_*`
  ids. `PaymentProvider` port; no Polar types in `domain/`. Leave later via
  Polar's vault export, not a schema rewrite.

## Phase 0 defaults (locked)

No custom CLI · API via **gunicorn** + uvicorn workers · delivery via **`pgq run`** ·
UUID job ids · htmx dashboard later · uv for deps · **Python 3.14** · Postgres 17 (local).

**Perf stance (light):** IO-bound delivery on asyncio + uvloop; single pooled
`httpx2.AsyncClient`; no event-loop blocking; free-threaded build only if a
CPU hotspot is measured. Add a rough jobs/sec benchmark in Phase 5.

---

## Phase 0 — Foundations (days 1–3)

- [x] `pyproject.toml` + `uv.lock` — managed with **uv** (`uv sync`, `uv run`); no custom CLI
- [x] Config: DB URL, signing secret, **direct listener DSN** (non-pooled)
- [x] FastAPI app + `GET /health`
- [x] Process entrypoints: gunicorn (API) + `pgq` (worker later) — no `stf`
- [x] Docker Compose: Postgres + API (config validates; build/up needs Docker daemon)
- [x] Dockerfile (multi-stage, `uv sync`)
- [x] Smoke test green (`uv run pytest`)
- [x] Schema via pgqueuer + Stafett jobs table (delivery/DLQ tables expand in Phase 2)
- [ ] Spelling test in parallel (3 English-speaking devs)
- [x] Verify `docker compose up` end-to-end

**Exit:** `docker compose up` → `/health` responds; `uv run pytest` passes.
Code exit met; container run pending a live Docker daemon.

---

## Phase 1 — Vertical slice (week 1)

- [x] Job models shaped for MCP call-now / fetch-later (`job_id` + status URL)
- [x] `POST /enqueue`
- [x] `GET /jobs/{id}`
- [x] Push worker: dequeue → HTTPS POST → ack on 2xx (in-memory adapter)
- [x] Tests: enqueue + successful delivery
- [x] Pgqueuer adapter + Postgres integration test

**Exit:** enqueue → callback hit → status = delivered is proven in-memory and
via Postgres/pgqueuer integration tests.

---

## Phase 1.5 — Architecture reshape (before Phase 2)

Behavior-preserving move to hexagonal (ADR 0007) + services (ADR 0006). No new
features mixed in.

- [x] `domain/jobs/` (frozen-dataclass models, errors, ports/input+output, service)
- [x] `adapters/{api,queue,http}` — move existing api/queue/delivery under adapters
- [x] Extract `JobService`; endpoints call the service, not `QueueBackend`
- [x] `CallbackClientPort` + httpx2 adapter for delivery
- [x] Import-guard test: `domain` must not import adapters/pgqueuer/httpx2/fastapi
- [x] Decide pgqueuer integration **A** (engine owns loop; ADR 0009)

**Exit:** 7 tests green after the move; guard test passes.

---

## Phase 2 — Delivery reliability (weeks 2–3)

The product. Every path needs a test.

- [x] Retries + exponential backoff
- [x] Max attempts → DLQ
- [x] HMAC via **Standard Webhooks** (no custom scheme)
- [x] Signature verification golden tests
- [x] DLQ replay (dashboard + single/bulk endpoints; the append-only
      `pgqueuer_log` keeps attempt history intact while `requeue_jobs()` gives
      the replay a fresh retry budget)
- [x] Delivery attempt log (from `pgqueuer_log`; status and latency for the
      final attempt only, and the response snippet is no longer stored — ADR 0036)

**Exit:** met — fail → retry → DLQ → replay is proven end to end against
Postgres in `tests/test_replay_history.py`; signing verifies.

---

## Phase 3 — Scheduling + ops (week 4)

- [x] Delayed delivery (`execute_after`)
- [x] Cron → HTTP
- [x] Priority + dedupe key
- [x] ~~OpenTelemetry / Prometheus export~~ — replaced by Logfire (ADR 0044);
      Prometheus queue-depth metrics still open
- [x] Footgun docs: pgbouncer listener + concrete autovacuum settings

**Exit:** met — cron fires enqueue a delivery job; delayed job waits;
priority/dedupe work; footgun docs filled.

---

## Phase 4 — Dashboard + Fly deploy (weeks 5–6)

- [x] Dashboard: backlog, DLQ inspect/replay, per-endpoint delivery logs
  - Resolved: own Jinja2 + htmx server-rendered app under
    `backend/src/stafett/adapters/web/`, not a pgqueuer fork and not an SPA.
    Live traffic over SSE backed by Postgres LISTEN/NOTIFY.
- [x] Operator login + API token management (session cookie, CSRF, `stf_` tokens)
- [x] Real `deploy/Dockerfile` (multi-stage uv; also copies `docs/` and sets
      `STAFETT_DOCS_DIR` for the in-app docs shell). `docker compose up --build`
      verified: `/health`, `/`, `/docs`, `/app` login redirect, bearer-enforced
      `/enqueue`, static assets, and the SSE stream all respond.
- [x] `deploy/fly.toml` filled out; `fly launch` / `fly deploy` documented
- [x] Authenticated `fly config validate` and first `fly deploy` verified — the
      in-memory preview (`memory_app`) is live on Fly at `https://stafett.dev`
      with a custom domain and TLS. Postgres-backed deploy still pending.
- [ ] Fly Postgres (or attach existing): **listener uses direct DSN**, not pooled proxy
- [x] Whole-request cap at 2 MiB, per ADR 0011. Fly Proxy has no configurable
      body-size limit, so it is enforced in application middleware
      (`RequestSizeLimitMiddleware`, outermost on both apps).
- [x] LICENSE (proprietary, all rights reserved — ADR 0026, not MIT) + README
      with SEO one-liner

**Exit:** stranger can Compose locally *or* `fly launch` a working demo.

---

## Phase 5 — Launch readiness (weeks 7–8)

- [ ] Examples: Stripe webhooks, Next.js onboarding email, outbox any-language
- [ ] Docs hardened (idempotency / at-least-once everywhere)
- [ ] Rough throughput smoke benchmark
- [ ] Launch essay + Show HN title
- [ ] Fly demo app live for HN readers

**Exit:** cold-clone tutorials work; Fly path works; kill metrics defined.

---

## Phase 6 — Launch + 90-day gate

Channels: Show HN, r/nextjs, r/selfhosted, Supabase/Neon, Lobsters.

| Metric | Target |
|---|---|
| Stars | 500–1,000+ |
| Reported deployments | 10+ |
| External contributors | 3+ |
| Docker pulls | thousands |

**Miss:** fold HTTP layer into pgqueuer; do not build cloud.
**Hit:** unlock fast-follows below.

---

## Fast-follows (post-validation only)

1. MCP async task adapter (SEP-1686) — API already shaped for it
2. Extend MCP server for enqueue/inspect
3. TypeScript SDK, then Go
4. Pull / long-poll endpoint
5. Basic chaining / fan-out *if* issues demand it
6. Benchmarks + partitioning if users hit limits

Monetization deferred. Best solo fit later: separate commercial dashboard. Never gate the core queue.

---

## Infra notes (Fly.io)

- **Local** = Compose. **Reference deploy / public demo** = Fly.
- App (gunicorn) and worker (`pgq run`) may share a Machine or run as two;
  prefer one Machine until scale forces a split.
- Postgres: Fly Postgres is fine for demos; production users bring their own. Document both.
- `LISTEN/NOTIFY` breaks under transaction pooling — set `LISTENER_DATABASE_URL` to a direct session. Call this out in Fly docs; it's the #1 footgun for serverless/pooled Postgres.
- Secrets via `fly secrets` (signing key, DB URLs). Never log them.
- Railway/Render marketplace templates are **out** for now; revisit only if Fly friction shows up at launch.

---

## Frozen non-goals

Multi-tenant fairness beyond ADR 0004's hosted tier plan · DAGs/workflows ·
inbound webhook gateway · SSO/RBAC · Kafka/SQS ingestion. Hosted product
direction is governed by ADR 0024.
