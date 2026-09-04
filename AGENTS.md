# Stafett — Guide for AI Coding Agents

Primary reference for AI coding agents working on the Stafett codebase.

Stafett is an HTTP job queue on Postgres. Clients `POST /enqueue`; we deliver each
job to the HTTPS destination they name with retries, backoff, HMAC signing, and a
dead-letter queue. **Status:** pre-alpha.

Related docs: [README.md](README.md) (local setup), [notes/decisions/](notes/decisions/)
(numbered ADRs), [notes/roadmap.md](notes/roadmap.md) (state and next action),
[docs/](docs/) (published prose: getting started, API reference, configuration,
deployment, troubleshooting).

## Start here

Read `notes/roadmap.md` first — the **Session handoff** block at the top holds the
current state, the open blocker, and the next action. Update the handoff block
before you finish.

## Issue tracking

GitHub Issues on this repo is the issue tracker (since 2026-08-11). New bugs,
gaps, and follow-ups get an issue, not a roadmap bullet; the roadmap keeps
narrative state and the MVP gates, issues carry the actionable backlog.
Milestones: `beta` (blocks inviting users), `beta-hardening` (users will hit
these during beta), `paid-ga` (gates paid tenants / GA). Views over the backlog
live in the "Stafett — beta launch" project
(https://github.com/users/janbjorge/projects/1). Close an issue in the commit
that resolves it (`Closes #N`).

## Quick Reference

Python 3.14, `uv`, `ruff`, `mypy` (strict), FastAPI, pgqueuer (queue engine),
PostgreSQL 17, Docker Compose locally, GitHub Actions CI, reference deploy on Fly.io.
Tool and dependency versions are pinned in `backend/pyproject.toml` / `backend/uv.lock`,
never in this file. Line length is ruff's default 88; imports are grouped stdlib,
then third-party, then local (ruff `I`).

Python commands run from `backend/` (CI and pre-commit both set that directory):

```bash
uv sync                                       # install deps into .venv
uv run pytest                                 # full test suite
uv run pytest tests/test_delivery.py::test_x  # single file / single test
uv run ruff check . --fix                     # lint + auto-fix
uv run ruff format .                          # format
uv run mypy .                                 # type check
uv run pre-commit run --all-files             # same checks as .github/workflows/ci.yml
uv run pre-commit install                     # git hook, once per clone
```

Postgres-backed tests (`test_*_pg.py`, `test_pgqueuer_integration.py`) start a
throwaway `postgres:17` testcontainer, so they need a running Docker daemon.

From the repo root:

```bash
docker compose up             # local stack: Postgres + schema runner + 3 origins + worker

# run processes (no custom CLI — use the tools we already depend on)
gunicorn stafett.app:web_app -k uvicorn.workers.UvicornWorker -b 0.0.0.0:8000
pgq run …                     # delivery worker (pgqueuer CLI)
```

Escape hatch: `SKIP=pytest git commit …` or `git commit --no-verify`.

Three origins, two deployables (ADR 0047). Locally, compose gives one service
per origin, told apart by port rather than by host:

- http://localhost:8000 — public site and prose docs (`site_app`)
- http://localhost:8001 — control plane at its root (`control_app`; needs
  `STAFETT_OPERATOR_PASSWORD` + `STAFETT_SESSION_SECRET`, which compose sets to
  dev-only values)
- http://localhost:8002 — job API and the OpenAPI explorer (`api_app`)

`/docs` is the prose documentation shell on the site, so the OpenAPI explorer
lives at `/api-docs` on the API origin, beside the schema it loads. In
production `web_app` serves the first two from one process, split on `Host`.

## Codebase Map

- `backend/src/stafett/domain/` — pure core: frozen dataclasses, services, ports.
  `jobs/` (models, service, delivery, limits, headers, url_safety, views, errors,
  `ports/`), plus `auth.py`, `accounts.py`, `billing.py`,
  `email.py`. Never import FastAPI, Pydantic, httpx2, pgqueuer, or adapters here.
- `backend/src/stafett/adapters/api/` — FastAPI + Pydantic input adapter. Keep thin.
- `backend/src/stafett/adapters/queue/` — queue-engine output adapters and worker
  inputs (pgqueuer backend and worker, envelope, in-memory backend for preview/tests).
- `backend/src/stafett/adapters/http/` — callback transport and Standard Webhooks signing.
- `backend/src/stafett/adapters/email/` — transactional email output adapters
  (Resend, plus stand-ins for tests and a laptop) and the message copy.
- `backend/src/stafett/adapters/persistence/` — Stafett-owned query classes
  (jobs, accounts, tokens, billing, usage, read models) and the schema runner.
- `backend/src/stafett/adapters/web/` — server-rendered control plane: Jinja2 + htmx
  input adapter, `templates/`, `static/`, session guard, the SSE change feed, and
  `hosts.py` (the `Host`-header dispatcher for the web service). Templates and
  assets live here (not `frontend/`) so they package with the app that serves them.
- `backend/src/stafett/adapters/events.py` — LISTEN/NOTIFY fan-out to SSE subscribers.
- `backend/src/stafett/adapters/observability.py` — Logfire wiring for both
  processes (ADR 0044). Off unless `LOGFIRE_TOKEN` is set.
- `backend/src/stafett/app.py` — composition root. `build_services()` wires
  adapters to domain ports and returns a `Services`; `create_site_app`,
  `create_control_app`, `create_api_app`, and `create_web_app` build the HTTP
  surfaces from it. There is no combined app: `/` is the landing page on one
  origin and the dashboard overview on another.
- `backend/migrations/` — pre-alpha: **one** SQL file (`0001_schema.sql`), in two
  halves. The first is pgqueuer's own schema, vendored verbatim from
  `uv run --frozen pgq sql install` between the generated markers; regenerate it
  rather than hand-editing. The second is Stafett's tables. Edit in place and wipe
  the local DB rather than appending a migration log. The runner applies a file
  once and records it in `stafett_schema_migrations`, because the generated half
  is not idempotent. Numbered forward migrations come after we leave pre-alpha.
- `backend/tests/` — pytest suite (`asyncio_mode = "auto"`, warnings are errors).
- `deploy/` — `Dockerfile`, `fly.toml` (web service), `fly.api.toml` (API service
  and delivery worker, not deployed yet).
- `examples/` — runnable integration samples that back the tutorials.
- `frontend/` — signpost only; the dashboard code is `adapters/web/`. No build step.
- `docs/` — public · `notes/` — internal planning, tracked in git but never
  published to the docs site or linked from the README.

## Performance (keep a light eye)

- Delivery is IO-bound (HTTP callbacks). A single asyncio process on uvloop
  saturates a DB connection before needing more processes — don't add process
  fan-out speculatively.
- Reuse one `httpx2.AsyncClient` (pooled) for delivery; never one client per job.
- Never block the event loop (no sync DB/HTTP/`time.sleep` in async paths).
- 3.14 free-threaded build is an option only if a CPU-bound hotspot appears;
  HMAC/signing is cheap, so default (GIL) build is fine. Measure before switching.

## House Rules (non-negotiable)

**Commit straight to `main`.** No pull requests, no long-lived feature
branches. Commit and push directly to `origin main`; pre-commit (ruff, mypy,
pytest) still gates every commit. Before committing, `git fetch origin` and
make sure local `main` is up to date with `origin/main` (rebase onto it if
not) — pushing from a stale base is how one agent's work clobbers another's.
If a push is ever non-fast-forward, the only recovery is
`git push --force-with-lease`; plain `--force` is banned, no exceptions.

**Never invent crypto.** HMAC signing follows the Standard Webhooks spec (ADR 0016).

**Delivery copy leads with "typically once" (ADR 0031).** Semantics stay
at-least-once: an attempt Stafett cannot verify is retried rather than dropped, so
duplicates are possible and consumers must be idempotent. Every doc that describes
delivery says so, keeps the term "at-least-once", and never claims exactly-once.

**pgqueuer owns queue state (ADR 0036).** Status, attempts, priority,
`execute_after`, dedupe key, and the delivery request itself live in the engine's
tables. Never add a Stafett column that restates one: `stafett_jobs` is an
ownership ledger, and `stafett_job_state` is the view that joins it back to the engine.

**A replay must not rewrite history (ADR 0021).** `requeue_jobs()` resets the
engine's per-row counter, which is what gives a replayed job a fresh retry budget
(`Job.cycle_attempts`), while the count an operator sees comes from the append-only
`pgqueuer_log` and only ever climbs (`Job.attempts`).

**A dead delivery must raise.** An entrypoint that returns normally tells the
engine the job succeeded. `DeliveryExhaustedError` plus `on_failure="hold"` is what
parks a job in the DLQ with its request intact for replay.

**LISTEN/NOTIFY needs a direct, non-pooled connection.** pgbouncer transaction
pooling breaks listeners. Never route the listener through the pool — on Fly
Postgres either.

**The session owns the tenant.** `web.routes.current_tenant(request)` reads the
signed session and nothing else. A tenant must never be resolvable from a query
parameter, form field, or header on the dashboard.

**Each origin keeps to itself (ADR 0047).** The session cookie is `__Host-`
prefixed, so it carries no `Domain` and cannot cross to a sibling. The public
site runs without `SessionMiddleware` and must never issue a `Set-Cookie`; the
API runs without one too. Session *reads* go through `session.read_session`,
which returns an empty mapping where there is no middleware — a public page that
reaches for `request.session` directly will assert. A link to another origin is
an absolute URL built with the `site_url` / `app_url` / `api_url` template
globals; a root-relative one is a 404 on the wrong host. The origins themselves
come from `STAFETT_{SITE,APP,API}_BASE_URL`, never from the request.

**Authentication follows the OWASP cheat sheets (ADR 0041).** They are normative
for login, sessions, emailed tokens, and the tenant boundary; read that ADR before
changing any of them, and record a deviation in it rather than in code. The
mechanical half is enforced by `tests/test_security_invariants.py`: every mutating
dashboard route validates CSRF, every control-plane route requires an operator, and
every tenant-scoped query filters on the tenant or is listed there with a reason.

**Email goes through the `EmailSender` port (ADR 0037).** Provider choice is a
composition-root branch in `app.build_email_sender`; never import a provider adapter
from a service or a domain module. A login link is a live credential: never log it
(the `LoggingEmailSender` does, which is why it is refused whenever a real provider
is configured), and never take its origin from the request —
`STAFETT_APP_BASE_URL` decides.

**Billing checkout is Polar behind a port (ADR 0049).** `PaymentProvider` and
`Entitlement` live in `domain/billing.py`; the Polar adapter (when it exists) lives
under `adapters/billing/` and is imported only from the composition root. Never
import Polar from domain or a service. Store `provider_customer_id` /
`provider_subscription_id`, never `polar_*`. Hosted redirect, not an embed. Stafett
owns the meter — do not ingest delivery attempts as Polar usage events. Call Polar
over httpx2 like Resend; do not add the Polar SDK.

**Never log payloads, destination URLs with secrets, or signing keys.**

**Telemetry is one-way and carries no customer data (ADR 0044).** Logfire is
wired in `adapters/observability.py`, gated on `LOGFIRE_TOKEN`, and silent
without it. Never call `logfire.instrument_httpx()`: it injects `traceparent`
into every delivery, handing our trace ids to a customer-chosen endpoint, and
it records the destination URL with its query string in an attribute scrubbing
is documented never to touch. Endpoint arguments are dropped wholesale, and
`/login/verify` is excluded because a login link is a credential. Never run
gunicorn with `--preload`: workers would import the app before configuring and
export nothing.

**Dashboard CSP is strict.** `default-src 'self'`, no `unsafe-inline`, no CDN. That
rules out inline `style` attributes as well as inline scripts — `style-src` covers
both — so dynamic sizing uses CSS classes. htmx is vendored under
`adapters/web/static/vendor/`; never add a CDN link for script. The only off-origin
fetch is the Inter webfont from Google Fonts (ADR 0023), which the design depends
on; `style-src`/`font-src` name those two origins and nothing else. Don't widen the
policy further without an ADR.

**Live regions do not animate (ADR 0048).** Nothing driven by the change feed or
by a poll carries `transition:true`: htmx implements it with
`document.startViewTransition`, which snapshots the document per swap, and an
update the operator did not cause has nothing to animate from. Where the feed is
live the fragments' interval is a 60s backstop, not the refresh — a fragment
renders its own `hx-trigger`, so `_fragment` has to keep passing `url_for_events`.

**JSON encode/decode is `orjson` (ADR 0015).** No stdlib `json.loads` /
`json.dumps` for Stafett-owned job JSON.

**Migrations:** `TEXT` for string columns, never `VARCHAR`. Enum-like values are
`TEXT` with a `CHECK` constraint. Single-column primary keys only (ADR 0040), and
the Postgres wiki's "Don't Do This" list is a schema rule (ADR 0038).

**Triple-quoted SQL everywhere**, including one-liners, tests, and fixtures:

```python
row = await self.connection.fetchrow(
    """
    SELECT * FROM stafett_job_state WHERE tenant_id = $1 AND id = $2
    """,
    str(tenant_id),
    job_id,
)
```

**All database operations are async** (asyncpg). Query classes are frozen
dataclasses that accept a connection (ADR 0006); endpoints call input services and
the domain reaches out through output ports (ADR 0007). Pydantic stays at the API
boundary.

**Custom exception classes for domain errors** (e.g. `JobNotFoundError`), carrying
the relevant ids as attributes; HTTP adapters translate them at the boundary.

**Logging**: `_log = logging.getLogger(__name__)`, context via `extra={}`,
`_log.exception()` in handlers.

**Scope is frozen.** No DAGs/workflows, inbound webhook gateway, or broad
enterprise surface. Free-tier tenancy is limited to ADR 0004; paid customers get
dedicated Stafett + Postgres. Ask before adding surface area. Keep the enqueue and
status endpoints compatible with the MCP async task lifecycle (call-now,
fetch-later) — don't break that shape.

## Style

- Type hints required on every function, mypy strict, modern syntax: `int | None`,
  `list[str]`, unquoted self-referential return types.
- `typing.Any` is banned; mypy enforces it (`disallow_any_explicit`). When a value
  is genuinely heterogeneous, type it `object` and narrow with `isinstance` —
  `object` is allowed and used deliberately (e.g. `Job.payload`, asyncpg query
  `*args`). `[[tool.mypy.overrides]]` in `backend/pyproject.toml` turns the check
  off only for modules where a third-party library's own stubs force an `Any`
  (Pydantic's `BaseModel`/`BaseSettings` internals, FastAPI's
  `APIRoute.endpoint: Callable[..., Any]`) — that's a stub artifact, not license
  to add `Any` to new code.
- Prefer dataclasses whenever possible — `@dataclass(frozen=True, slots=True)` for
  domain and internal types. Pydantic models only for request/response bodies
  (ADR 0006); don't reach for a plain class or a Pydantic model where a dataclass
  does the job.
- Domain identifiers are NewTypes, not bare `str` (ADR 0008). Resources are managed
  with context managers (ADR 0010).
- Default: no comments, no docstrings — noise. Add one only when it carries the
  *why* (invariant, ADR, trap) that isn't obvious from the code. Don't restate
  what the code does, don't reference callers (`# used by X`) or tickets, and
  don't leave `# TODO` or `# removed` behind.
- Every delivery path needs a test: retry, backoff, signature verification, DLQ, replay.
