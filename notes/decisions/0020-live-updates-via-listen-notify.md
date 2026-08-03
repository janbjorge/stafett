# 0020 — Live Dashboard Updates via Postgres LISTEN/NOTIFY

**Status:** accepted (2026-08-03)

## Context

The dashboard should show delivery traffic as it happens rather than on a manual
refresh. The obvious shape (an in-process event bus the API publishes to) does
not work here: the API (`gunicorn`) and the delivery worker (`pgq run`) are
**separate processes**, and almost every interesting transition
(`delivering`, `retrying`, `delivered`, `dead`) originates in the worker. An
in-process bus in the API would only ever see enqueues.

The alternative considered was periodic polling from the browser. Simple, but it
either wastes queries on an idle queue or lags on a busy one, and every open
dashboard multiplies the cost.

## Decision

- The change feed **originates in Postgres**: an `AFTER INSERT OR UPDATE OF
  status` trigger on `stafett_jobs` calls `pg_notify` on channel
  `stafett_jobs`. Every writer is covered regardless of process.
- The notification payload carries **identifiers and status only**. No payload
  body, callback URL, or header. This respects the logging rule and stays far
  under the 8000-byte NOTIFY limit.
- **One** `LISTEN` connection per API process, on `settings.listener_dsn`,
  feeding a `JobEventBroker` that fans out to one bounded `asyncio.Queue` per
  connected browser. Opening ten dashboards does not open ten listeners.
- The connection is **direct and non-pooled** (ADR 0010 context manager,
  `open_broker`). pgbouncer transaction pooling silently breaks listeners.
- Browsers consume `GET /events/jobs` as SSE. A burst is coalesced over a short
  window so a hundred deliveries cost one re-render.
- **Push split.** Filter-independent regions (metric strip, DLQ badge, freshness)
  are rendered server-side and pushed as HTML, swapped via `sse-swap` with no
  follow-up request. Filter-dependent regions (jobs and DLQ table bodies) cannot
  be pushed blind (the server does not know each client's status filter, search
  term, or page), so they receive a bare `jobs-changed` signal and refetch their
  own fragment with their filters still baked into `hx-get`.

## Consequences

- Live updates work no matter which process changed the job, with one connection
  and no polling.
- Subscriber queues are bounded and overflow is **dropped**, not buffered. Safe
  because an event is a refresh hint, not a log: coalescing under load is the
  desired behaviour.
- SSE needs an unbuffered response, so `GZipMiddleware` must never be applied to
  `text/event-stream`.
- Pushed HTML is collapsed to a single line. SSE frames are newline-delimited, so
  multi-line markup would be split across `data:` lines and rejoined by the
  browser.
- Without a Postgres listener (the in-memory `create_app()`), there is no broker
  and `/events/jobs` answers `501` rather than pretending to stream.
- The relative "updated Ns ago" label is ticked client-side from a `data-since`
  attribute. A push-only label would freeze at "just now" on a quiet queue.
