# 0018 — Server-Rendered Control Plane (Jinja2 + htmx, No Build Step)

**Status:** accepted (2026-08-03)

## Context

The dashboard must show backlog, DLQ inspect/replay, and per-endpoint delivery
logs. The roadmap left the approach open: adapt pgqueuer's FastAPI+htmx
dashboard, or build a separate SPA (River's `riverui` as precedent).

Neither fits. pgqueuer's dashboard surfaces *queue engine* internals; operators
need *delivery* state (attempt history, endpoint health, dead-letter reasons),
which is Stafett-owned data pgqueuer knows nothing about. A separate SPA adds an
npm toolchain, a second deployable, and a client-side data layer duplicating
what the domain already models, for a handful of tables.

The dashboard is also the most privileged surface in the product: it revokes
credentials and replays traffic.

## Decision

- Own server-rendered app under `backend/src/stafett/adapters/web/`, treated as
  an **input adapter** like the API (ADR 0007). It calls input services and
  reads through a `JobReadPort`; it never touches a queue backend directly.
- **Jinja2 + htmx 2, both vendored.** No npm, no bundler, no CDN. htmx and its
  SSE extension are checked-in static files.
- Templates and `static/` live **inside the package**, not in top-level
  `frontend/`, because a server-rendered app must ship its own assets. The
  `frontend/` directory survives as a signpost.
- Read side gets its own projections (`domain/jobs/views.py`) and port. The
  dashboard needs joins and aggregates no entity owns, and paging arithmetic and
  health banding belong in tested pure code, not a template.
- **Strict CSP:** `default-src 'self'`, `frame-ancestors 'none'`, no
  `unsafe-inline`. Everything executable is on-origin; the Inter webfont is the
  single off-origin exception (ADR 0023).
- Interactivity is server-driven: fragment endpoints plus `hx-boost`,
  `hx-push-url`, and View Transitions. `static/app.js` is small and stateless.

## Consequences

- One deployable, one language, no build step. A contributor edits an HTML file
  and reloads.
- `style-src 'self'` also governs style **attributes**, so inline `style` is
  banned alongside inline `<script>`. Dynamic sizing must use CSS classes: the
  sparkline uses `.bar-h-*` in 5% steps. A test asserts no page emits either.
- Inter is fetched from Google Fonts because the design's 850 display weight has
  no substitute; ADR 0023 supersedes this ADR's original no-webfont stance and
  records the trade-off.
- `/docs` is the prose documentation shell, so FastAPI's OpenAPI explorer moved
  to `/api-docs`. Leaving it on the default would have shadowed the docs pages,
  since routes match in registration order.
- Read projections deliberately do not select `payload` or `headers`, making it
  structurally impossible for a template to leak them.
- Responses are gzipped **except** `text/event-stream`; gzip buffers a stream and
  would stall live updates. Versioned asset URLs (`?v=<version>`) are served
  `immutable`, so a repeat page load revalidates nothing.
- **ETag / 304 on fragment endpoints was dropped.** It is incompatible with the
  `cache-control: no-store` that authenticated pages need: with `no-store` the
  browser never revalidates, so an ETag would never be consulted. Getting the
  304 would mean weakening to `no-cache` and letting operator data sit in the
  browser cache after log-out. Not worth it: the fragments are small and their
  queries are indexed.
