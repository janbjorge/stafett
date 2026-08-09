# 0036: pgqueuer owns queue state; `stafett_jobs` is an ownership ledger

**Status:** accepted (2026-08-09)
**Supersedes:** ADR 0021

## Context

`stafett_jobs` had grown a second copy of the queue: `status`, `attempts`,
`attempt_offset`, `priority`, `execute_after`, `dedupe_key`, `payload`, and
`headers` all restated something pgqueuer already stores, and
`stafett_delivery_attempts` restated the existence of every attempt already in
`pgqueuer_log`. Two systems held the same facts, with the worker writing both
inside one transaction and nothing but discipline keeping them agreed.

The engine's schema also arrived out of band — `pgq install` at deploy time in
`docker-compose.yml` and `Queries().install()` in the test fixtures — so the
database Stafett runs against was assembled from two sources.

pgqueuer 1.3.2 covers more than the code assumed: `on_failure="hold"` parks a
failed job in the queue table with its payload and headers intact (the DLQ),
`requeue_jobs()` returns it with a reset counter (replay), `pgqueuer_log` is
append-only per attempt with a traceback (the history), and `aggregate_logs`
only marks rows aggregated rather than deleting them.

## Decision

1. **The engine's schema is ours to install.** `pgq sql install` output is
   vendored verbatim into the first half of `backend/migrations/0001_schema.sql`.
   It is not idempotent, so the runner applies a file once and records it in
   `stafett_schema_migrations`. No `pgq install` step anywhere.
2. **`stafett_jobs` keeps only what pgqueuer has nowhere to put:** the public
   UUID, the engine job id, `tenant_id`, `url`, `created_at`, `updated_at`, and
   the final attempt's `last_status_code` / `last_latency_ms`. Nothing else may
   restate engine state.
3. **Status and attempts are derived**, through the `stafett_job_state` view: a
   live queue row wins, otherwise the newest log row decides. Attempts are
   counted from the log, so they climb across replays even though the engine's
   own counter resets.
4. **The delivery request lives in the queue payload** as a JSON envelope (URL,
   body, forwarded headers, hop). The engine deletes it on success and holds it
   on failure, which is exactly the lifetime it should have.
5. **Reads return `JobState`, not `Job`.** A read cannot promise a body or
   callback headers, because for a delivered job they are gone. The type says so.
6. **A dead delivery raises.** `DeliveryExhaustedError` out of the entrypoint,
   with `on_failure="hold"`, is what makes the engine park a job as `failed`.
   Returning normally would be recorded as a success.
7. **`stafett_delivery_attempts` is deleted.** History comes from `pgqueuer_log`.

## Consequences

- The write path has one owner per fact. A tenant-scoped dashboard still works
  after a job is delivered, which is the one thing the ledger exists for.
- ~470 lines of hand-rolled queue mechanics are gone: the attempt table and its
  adapter, `attempt_offset`, the replay dedupe-key suffix, and the cancel path's
  scan of the queue table by payload.
- **Intermediate attempts lose their status code and latency.** pgqueuer builds
  `additional_context` itself and the only field a handler influences is a
  free-text `reason`; success rows carry no traceback at all. The ledger keeps
  the *final* attempt's, which is what the DLQ and the last row of the job detail
  page show. Restoring full per-attempt HTTP detail means either an upstream
  change or a Stafett table that holds only HTTP telemetry.
- Reads join three relations where they used to hit one. The indexes that matter
  (`pgqueuer_log (job_id, created DESC)`, `stafett_jobs (engine_job_id)`) exist;
  this has not been measured under load.
- The change feed moved to the ledger and lost its `status` field, which is why
  cancel and replay explicitly touch `updated_at` (ADR 0020).
- Upgrading pgqueuer now means regenerating the vendored half of the migration
  and re-reading `pgq sql upgrade`, rather than letting a deploy-time install
  drift ahead of us.
