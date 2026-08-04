# 0028: Nest queue knobs under `queue`

**Status:** accepted (2026-08-04)

## Context

`POST /enqueue` (and `POST /schedules`) mixed destination/content fields
(`callback_url`, `payload`, `headers`) with queue-policy knobs
(`delay_seconds`, `priority`, `dedupe_key`) at the top level. More knobs are
expected (`execute_at`, timeouts, attempt budgets, and possibly callback
`method`). A flat bag stays curl-friendly for a handful of scalars, but the
growing policy set needs a clear home so destination and content stay stable.

CloudEvents and gRPC-JSON both keep opaque payload separate from attributes;
they do not require nesting every attribute. Nesting here is a Stafett API
ergonomics choice for the *interpreted* queue policy, not a port of those
specs.

## Decision

- Nest enqueue/schedule **queue policy** under a `queue` object at the HTTP
  boundary (Pydantic schemas only).
- Enqueue: `queue.delay_seconds`, `queue.priority`, `queue.dedupe_key`.
- Schedules: `queue.priority` on create and in `ScheduleResponse`.
- Keep `callback_url`, `payload`, and `headers` top-level. Destination is not
  queue policy; when HTTP method support lands, add it beside `callback_url`
  (or under a small `callback` object) — not inside `queue`.
- Domain commands (`EnqueueJob`, `CreateSchedule`) and persistence stay flat.
  Adapters unpack `body.queue.*` when calling services.
- Control-plane HTML forms may keep flat field names; they are not the public
  JSON contract.

## Consequences

- Breaking change for any client sending top-level `priority` / `delay_seconds`
  / `dedupe_key`. Acceptable while pre-alpha; no dual-read compatibility layer.
  Request models use `extra="forbid"` so mistaken flat knobs return `422`.
- OpenAPI examples and `docs/api-reference.md` show the nested shape.
- Future queue knobs land under `queue` without reshaping destination/content.
