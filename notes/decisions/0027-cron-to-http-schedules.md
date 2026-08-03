# 0027: Cron → HTTP via Stafett-owned schedules

**Status:** accepted (2026-08-03)

## Context

Phase 3 needs recurring delivery: operators define a cron expression and an
HTTPS callback; Stafett should enqueue a normal delivery job on each fire.

pgqueuer already has `SchedulerManager` and a `pgqueuer_schedules` table, but
its `@schedule` decorator runs **Python callbacks in the worker process**. It
does not accept dynamic per-tenant HTTP destinations, payloads, or API-managed
lifecycle. Decorating one function per customer schedule is not a product API.

## Decision

Stafett owns schedule definitions in `stafett_schedules`. A single pgqueuer
cron entrypoint (`stafett.tick_schedules`, `* * * * *`) loads due rows and
enqueues ordinary Stafett jobs through `JobService` / `QueueBackend`.

- Each fire creates a new job with the schedule's callback URL, payload,
  headers, and priority. Delivery, retries, signing, DLQ, and replay are
  unchanged.
- Engine dedupe for a fire is `{schedule_id}:{fire_at}` so overlapping ticks
  cannot double-enqueue the same occurrence.
- Cron expressions are validated with `croniter`. `next_run_at` is advanced
  when a fire is claimed (`FOR UPDATE SKIP LOCKED` in Postgres).
- Schedules are managed over REST (`/schedules`) and the control plane
  (`/app/schedules`). There is no decorator-per-schedule registration.

## Consequences

- The worker must run the scheduler loop (`PgQueuer.run` / `sm.run`), not only
  the queue drain. `worker_factory` registers both the delivery entrypoint and
  the minute ticker.
- Schedule state is Stafett-owned and tenant-scoped; pgqueuer's schedule table
  only tracks the one internal tick entrypoint.
- Resolution is one-minute. Sub-minute crons are out of scope.
- OpenTelemetry remains deferred; this ADR does not add metrics export.
