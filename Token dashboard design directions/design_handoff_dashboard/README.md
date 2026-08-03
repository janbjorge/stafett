# Handoff: Stafett Control Plane + Docs Dashboard

## Overview
Redesign of Stafett's server-rendered control plane (`/app/*`) and docs shell (`/docs/*`): job overview, job ledger, job detail, API token management, and dead-letter queue. Built to sit inside the existing Jinja2 + htmx templates — no new frontend stack.

## About the design files
The bundled file (`Stafett Dashboard.dc.html`) is an **HTML design reference** — a static prototype showing layout, type, color, and content, not code to copy into the app. The task is to recreate these screens as Jinja2 templates rendered by `adapters/web/routes.py`, reusing/extending the existing `site.css` rather than introducing new CSS. Interactive bits (search, filter chips, checkboxes, pagination, htmx partial refresh) need real markup/htmx wiring — the prototype only shows their visual state.

## Fidelity
**High-fidelity.** Colors, type scale, spacing, and copy are final-intent. Layout structure (grid columns, hairline borders, table structure) should be recreated pixel-for-pixel using the existing `--ink/--paper/--muted/--line/--signal/--green/--amber/--red` tokens already defined in `site.css`.

## Screens

### Overview (`GET /app`)
- Sidebar (220px) + main content, full-height grid, 1px `--ink` right border on sidebar.
- Sidebar: `STAFETT` wordmark (Inter 850, -0.03em), nav list grouped by section (Overview/Jobs/DLQ/Tokens, then a "Docs" sub-group), active item gets a 2px `--signal` left border + bold. Operator/log-out line pinned to sidebar bottom.
- Page header: `.eyebrow` "Control plane" + `h1` "Overview", 1px `--ink` bottom rule, "updated 2s ago" mono timestamp right-aligned.
- 4-up metric strip in a `1px solid var(--ink)` box, vertical hairline dividers: Queued (ink), Retrying (amber), Dead (red), Delivered 24h (green). Numbers are Inter 850, 3rem, -0.04em, colored per status.
- Throughput sparkline: 19 CSS bar divs, height-coded, `--ink` at varying opacity, one bar highlighted solid `--signal` as the "now" tick. 48px tall, hairline baseline.
- Endpoint health: 3-col grid, 1px `--ink` border, each cell = endpoint host (mono, 12px, 600) + delivered% and latency or dead-count line colored green/amber/red by health.
- Recent jobs table (5 rows) linking to "view all" (Jobs) and each row to Job detail. Status shown via 7px colored dot + label.

### Jobs ledger (`GET /app/jobs`, filter via `GET /app/jobs/fragment`)
- Same shell, "Jobs" active in nav.
- Search input (top right of page header) — plain text input, 1px `--ink` border, no radius.
- Filter chips row: ALL (filled `--ink`/`--paper`), then QUEUED/RETRYING/DEAD/DELIVERED as outlined chips colored to match status, each with a live count. Selecting a chip should htmx-swap the table body from `/app/jobs/fragment`.
- Table: Job / Endpoint / Status / Attempts / Created / Updated / view link. All monospace for ids, timestamps, hosts.
- Pagination footer: left = "N–M of TOTAL" mono, right = Prev/Next, Prev disabled-style (muted border), Next active (ink border+text).

### Job detail (`GET /app/jobs/{job_id}`)
- Back link "← Jobs" above page header.
- Page header: eyebrow "Job", h1 = job id (mono), status pill top-right (bordered box, colored per status, uppercase mono).
- 4-up facts strip (Endpoint / Created / Attempts / Next retry) in a bordered box, vertical hairlines, values in mono 12.5px.
- A muted, bordered notice line: exact copy — "Payload, callback headers, and signing keys are never stored or displayed. Consumers must be idempotent — delivery is at-least-once." This must always render on this page regardless of job state (product constraint, not just copy).
- Delivery log table: Attempt / Disposition (status pill) / HTTP / Latency / Response (truncated, muted mono) / At. One row per attempt record already in the domain model.

### Tokens (`GET/POST /app/tokens`, `POST /app/tokens/{id}/revoke`)
- "Tokens" active in nav, no back link (top-level page).
- One-time reveal panel (shown only immediately after creation, this turn/request only): bordered in `--signal`, tinted background, monospace full secret + a "Copy" ghost button. Must never be re-shown after this page reload — the secret is not retrievable again.
- Inline create form: text input "New token name" (flex:1) + "Create token" solid button, same row.
- Table of existing tokens: Name / Prefix (masked, mono, e.g. `sk_live_9f24…`) / Created / Last used / Revoke action (red text link, should confirm before firing `POST /app/tokens/{id}/revoke`).

### Dead-letter queue (`GET /app/dlq` — new route, not yet in routes.py)
- "DLQ" active in nav; sidebar DLQ item also carries a live red count badge on every screen when count > 0 (see Overview/Jobs/DLQ nav in the mock).
- Page header eyebrow tinted red ("Control plane"), h1 "Dead-letter queue", bulk-action button top-right: "Replay selected (N)" solid red button, disabled/hidden at N=0.
- Table: checkbox column (bulk select) / Job / Endpoint / Attempts / Last error (red mono) / Died (relative time) / per-row "Replay" link (hits the existing `POST /app/jobs/{job_id}/replay`, bulk replay is a new endpoint).

## Interactions & behavior
- Filter chips and pagination on Jobs: htmx `hx-get` to `/app/jobs/fragment` with query params, swapping the `<tbody>` only (existing SSE-refresh pattern already does something similar on Overview — reuse it).
- DLQ checkboxes: enable/update the "Replay selected (N)" button count client-side (small inline `<script>` or htmx, no SPA state).
- Revoke and bulk-replay are destructive — both should get a native `confirm()` or a lightweight inline confirm state before the POST fires.
- No dark mode in this pass (explicitly deferred).

## State management
- All state is server-side/DB-backed (Postgres via pgqueuer + persistence adapters) — no client state beyond form inputs, filter selection, and checkbox selection.
- Job/DLQ tables should keep working with the existing SSE (`/events/jobs`) refresh-on-`sse:refresh`-or-10s pattern already on Overview.

## Design tokens (from existing `site.css` — reuse, don't redefine)
```
--ink: #11110f       --paper: #f4f1e8     --muted: #68675f
--line: #cfcbc0       --signal: #ff4d00    --green: #16794b
--amber: #a76000      --red: #b42318
```
- Text: Inter (400/500/600/700/850). Code/mono: JetBrains Mono or the existing SFMono/Consolas stack — pick one and use consistently (mock uses JetBrains Mono for prototyping purposes only; production should stay on the existing mono stack unless the team wants to add a webfont).
- Zero border-radius everywhere. No box-shadows in the app UI (the mock's outer card frame is a prototype artifact, not part of the design).
- Hairlines: `--ink` for structural borders (page rules, table header rule, grid boxes), `--line` for internal/lighter dividers.
- Eyebrow label style: 600 weight, 0.68rem (or 0.58-0.64rem when denser), letter-spacing 0.14–0.15em, uppercase, `--muted` color (or status color when labeling a status group).
- Status colors: queued = `--muted`/ink, delivering = `--signal`, retrying = `--amber`, delivered = `--green`, dead = `--red`. Applied via `.status-dot` (7px circle, inline) in tables and `.status-pill` (bordered uppercase box) on detail/header contexts — matches existing site.css conventions.

## Assets
No images/icons — text and hairline-rule based only, consistent with the existing brand's no-iconography approach.

## Files
- `Stafett Dashboard.dc.html` — full design reference (turn 1: three Overview directions explored; turn 2, screens `2a`–`2e`: the approved full flow — Overview, Jobs, Job detail, Tokens, DLQ). Screens `2a`–`2d` are final; `2e` (DLQ) is approved layout, not yet wired to a real route.
- Target implementation files: `backend/src/stafett/adapters/web/routes.py`, `backend/src/stafett/adapters/web/templates/*.html`, `backend/src/stafett/adapters/web/static/site.css`.
