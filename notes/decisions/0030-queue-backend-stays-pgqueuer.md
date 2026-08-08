# 0030: Queue backend stays pgqueuer on Postgres

**Status:** accepted (2026-08-08)

## Decision

pgqueuer on Postgres remains the only production queue backend. Redis on Fly
(Upstash) was evaluated as an alternative and is rejected.

Multi-tenant fairness is handled in two layers, on this schedule:

1. **Admission control (now, MVP blocker).** Per-token / per-tenant rate
   limits on `POST /enqueue`, plus a per-tenant backlog cap: reject with 429
   when a tenant already has more than N queued jobs. One scoped `COUNT` on
   `stafett_jobs` at enqueue. A tenant cannot flood the shared queue no matter
   what dispatch does.
2. **Dispatch fairness (before public free tier, per ADR 0004).** A
   fairness-key column and round-robin / weighted batch dequeue implemented
   upstream in pgqueuer, not hacked into Stafett. All Stafett jobs share one
   `stafett.deliver` entrypoint and pgqueuer entrypoints are registered
   statically, so per-tenant entrypoints are not a path. Interim escape hatch
   if ever needed sooner: a per-tenant in-flight cap inside `DeliveryService`
   (over cap raises `RetryRequested` with short backoff); accepted as ugly,
   schema-free, and temporary.

## Why not Redis

- **Fairness is a scheduling-policy problem, not a storage problem.** A Redis
  list is just a different structure to be unfair with; group fairness there
  is a paid BullMQ Pro feature we would rebuild by hand anyway.
- **Dual-write returns.** Job rows, attempt log, and queue state currently
  commit in one Postgres transaction. A Redis queue is a separate system next
  to the same Postgres tables.
- **We would rebuild a working, tested core.** Retries, DLQ, `attempt_offset`
  replay, attempt log, cron ticker, and the LISTEN/NOTIFY to SSE dashboard
  pipeline (ADR 0020) are all built on pgqueuer and green in CI.
- **Second stateful system.** One operator; one database is the ops story,
  and the product copy leads with "on Postgres, no Redis".
- **Upstash pricing meters per command**, which taxes queue polling patterns.

## Tenancy makes most of the fairness problem disappear

ADR 0004: paid tier is a dedicated Postgres and Stafett deployment per
customer, so shared-queue fairness does not exist there. Fairness only
matters on the shared free tier, and ADR 0004 gates it "before public free
tier", not before the first Postgres-backed deploy. The
bring-your-own-database hybrid sketched in `notes/hosted-pivot-risks.md`
would remove the shared queue entirely; another reason not to over-invest in
dispatch fairness before positioning settles.

## Relation to earlier ADRs

- **0003** said the engine "may be replaced or supplemented"; this ADR records
  that Redis was considered and rejected. The `QueueBackend` port stays (the
  in-memory adapter still needs it).
- **0009** (pgqueuer owns the delivery loop) is reinforced.
- **0004** is implemented, not changed: this ADR names the fairness mechanism
  and its timing.
- Nothing is superseded.
