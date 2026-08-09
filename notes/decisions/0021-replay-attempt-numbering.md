# 0021: Replay Attempt Numbering (`attempt_offset`)

**Status:** superseded by ADR 0036 (2026-08-09)

> The problem below is still real, and both halves of it still are: the history
> wants absolute numbering, the retry budget wants a counter that resets. The
> mechanism is gone. `stafett_delivery_attempts` no longer exists, so there is no
> `UNIQUE (job_id, attempt)` to collide with, and replay no longer creates a
> second queue entry. Both halves now fall out of the engine:
> `requeue_jobs()` updates the queue row in place so its counter resets on its
> own (the budget), while `pgqueuer_log` is append-only and keyed by a job id
> that survives the replay (the history). What survives from this ADR is the
> distinction between the two numbers — `Job.attempts` versus
> `Job.cycle_attempts` — and the bulk-replay reporting rule.

## Context

DLQ replay is the Phase 2 exit criterion. The naive implementation (set status
back to `queued` and re-enqueue) corrupts data in two ways.

**Attempt collision.** `stafett_delivery_attempts` is `UNIQUE (job_id, attempt)`
and records with `ON CONFLICT DO UPDATE`. The worker derives the attempt number
from pgqueuer's per-entry counter (`engine_job.attempts + 1`). A replay is a
*new* queue entry, so its counter restarts at 1, and the first replay attempt
**silently overwrites the record of the original attempt 1**. The evidence an
operator needs to understand why the job died would be destroyed by the act of
retrying it.

**Retry budget.** If the attempt number is made absolute instead, a job that
died at attempt 5 of 5 re-enters at 6, immediately exceeds `max_attempts`, and
dies again on its first try. Replay would be useless.

These pull in opposite directions: the log wants absolute, monotonic numbering;
the retry policy wants a counter that resets.

## Decision

Separate the two concepts.

- `stafett_jobs.attempt_offset INTEGER NOT NULL DEFAULT 0` records attempts spent
  in previous delivery cycles.
- Replay sets `attempt_offset = attempts`, status to `queued`, and
  `execute_after = now()`, guarded on `status = 'dead'` so a double-submitted
  replay cannot disturb a job already flying again.
- The worker computes the log's attempt number as
  `attempt_offset + engine attempts + 1`, **absolute and monotonic** across
  replays, so a record is only ever appended.
- The retry budget uses `Job.cycle_attempts` (`attempts - attempt_offset`),
  **per-cycle**, so a replay gets a fresh set of retries and backoff restarts
  from the initial delay.
- Re-enqueue uses a replay-qualified dedupe key. The original enqueue dedupes on
  the bare job id, so reusing it would be swallowed as a duplicate.

Bulk replay reports per-job outcomes instead of aborting: a selection an operator
submits can go stale between render and submit.

## Consequences

- Attempt history is append-only across any number of replays. The delivery log
  on the job detail page is a complete record.
- A replay behaves like a fresh delivery from the retry policy's perspective,
  which is what an operator who just fixed their endpoint expects.
- `attempts` is not "how many tries are left"; it is a total. Anything reasoning
  about the budget must use `cycle_attempts`.
- Locked by `tests/test_replay_history.py`, including the end-to-end
  fail → retry → DLQ → replay → deliver path against real Postgres.
