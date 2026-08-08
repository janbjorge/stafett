Dashboard code lives in the backend, not here.

The control plane is server-rendered, so its templates and static assets ship
inside the Python package that serves them:

    backend/src/stafett/adapters/web/
      routes.py      pages, fragment endpoints, SSE stream
      templating.py  Jinja2 environment and display filters
      security.py    session, CSRF, CSP / hardening headers
      events.py      JobEventBroker over Postgres LISTEN/NOTIFY
      docs.py        renders the repository's Markdown docs at /docs
      templates/     Jinja2 pages plus fragments/ for htmx swaps
      static/        site.css, app.js, vendor/ (htmx 2 + SSE extension)

This directory is kept only as a signpost. There is no build step, no npm, and
no `frontend/` toolchain to install.

## Resolved decision

The open question was whether to adapt pgqueuer's FastAPI+htmx dashboard or
build a separate SPA. Neither: Stafett has its own Jinja2 + htmx app.
pgqueuer's dashboard shows *queue* internals, while operators need *job
delivery*: the DLQ, attempt history, and endpoint health. A separate SPA would
add a build step and a second deployable for no benefit.

## Running it

`docker compose up` serves it at http://localhost:8000/app. The control plane
requires both `STAFETT_OPERATOR_PASSWORD` and `STAFETT_SESSION_SECRET`; with
neither set, the routes still mount but nobody can log in. The session secret
must be the same across all API processes, or gunicorn workers will reject each
other's session cookies.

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
- Dark mode is explicitly out of scope.
