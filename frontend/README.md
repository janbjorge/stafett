Dashboard code lives in the backend, not here.

The control plane is server-rendered, so its templates and static assets ship
inside the Python package that serves them:

    backend/src/stafett/adapters/web/
      routes/        pages, fragment endpoints, SSE stream (one module per group)
      templating.py  Jinja2 environment, display filters, cross-origin URL globals
      session.py     session state and its clocks
      session_guard.py  idle / absolute expiry and revocation
      csrf.py        token minting and validation
      middleware.py  CSP and hardening headers, body clip, gzip, static caching
      hosts.py       Host-header dispatch for the web service (ADR 0047)
      docs.py        renders the repository's Markdown docs at /docs
      templates/     Jinja2 pages plus fragments/ for htmx swaps
      static/        site.css, app.js, theme.js, vendor/ (htmx 2 + SSE extension)

`adapters/events.py` holds the JobEventBroker over Postgres LISTEN/NOTIFY.

This directory is kept only as a signpost. There is no build step, no npm, and
no `frontend/` toolchain to install.

## Resolved decision

The open question was whether to adapt pgqueuer's FastAPI+htmx dashboard or
build a separate SPA. Neither: Stafett has its own Jinja2 + htmx app.
pgqueuer's dashboard shows *queue* internals, while operators need *job
delivery*: the DLQ, attempt history, and endpoint health. A separate SPA would
add a build step and a second deployable for no benefit.

## Running it

`docker compose up` serves the control plane at http://localhost:8001, at the
root of its own origin (ADR 0047). The public site is on :8000 and the job API
on :8002. In production those are `app.stafett.dev`, `stafett.dev`, and
`api.stafett.dev`.

The control plane requires both `STAFETT_OPERATOR_PASSWORD` and
`STAFETT_SESSION_SECRET`; with neither set, the routes still mount but nobody
can log in. The session secret must be the same across all control-plane
processes, or gunicorn workers will reject each other's session cookies.

## What it ships

- Overview: queued / retrying / dead / delivered-24h counts, a throughput
  sparkline, endpoint health, and recent jobs
- Jobs: ledger with status chips, search by job id or endpoint, and paging
- Job detail: facts plus the full delivery-attempt log
- Dead-letter queue: last error per job, single and bulk replay
- Tokens: create (secret shown exactly once), list, revoke

Live updates use SSE at `/events/jobs`. A Postgres trigger notifies on job
change, one direct non-pooled listener connection feeds a broker, and the broker
fans out to every open dashboard. Regions that do not depend on a client's
filter are pushed as rendered HTML; the jobs and DLQ tables refetch their own
fragment when signalled, because the server cannot know each client's filter.

## Constraints worth knowing before editing

- No inline `style` or `script`. The CSP is `default-src 'self'` with no
  `unsafe-inline`, and `style-src` governs style *attributes* too. Dynamic
  sizing uses CSS classes (see `.bar-h-*`).
- Google Fonts is the only off-origin request, and only for Inter: the design's
  850 display weight has no local substitute (ADR 0023). Everything executable
  stays vendored under `static/vendor/`.
- The overview's recent-jobs table and the jobs ledger are different shapes on
  purpose. Five columns and a bare attempt count on the overview; Created, the
  attempt budget, and a view column on the ledger. Tests pin both.
- Never render a payload, callback header, or signing key. The read projections
  deliberately do not select them.
- Delivery copy follows ADR 0031 wherever delivery is described: typically
  once, retried when an attempt cannot be verified, with "at-least-once" kept
  in the text. Job detail carries this notice unconditionally.
- A link to another origin is an absolute URL built with the `site_url`,
  `app_url`, or `api_url` template globals. A root-relative one is a 404 on the
  wrong host.
- The public site has no session middleware, so it can never set a cookie. A
  public page must render with `with_csrf=False`, and anything reading the
  session must go through `session.read_session`.
