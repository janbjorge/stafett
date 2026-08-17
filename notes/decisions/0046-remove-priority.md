# 0046: Remove per-job priority

**Status:** accepted (2026-08-17)
**Partially supersedes:** ADR 0028 (its `queue.priority` clause)

## Context

Same principle as ADR 0045: the landing page is the product contract, and
priority appears nowhere on it. The removal scout confirmed the feature was
**write-only**: `queue.priority` flowed enqueue → engine and nothing ever
read it back. `JobState` has no priority field, the API and dashboard never
report it, and the Postgres replay path already dropped it silently — a
replayed job re-enqueued at the engine default regardless of what the
client originally asked for. The one place stafett code read priority was
the in-memory backend's claim order, which exists to mirror the engine.

A knob that cannot be observed and does not survive replay is not a
feature; it is surface area.

## Decision

1. **Delete the pass-through.** `queue.priority` on the enqueue API, the
   `priority` fields on `EnqueueJob` and `Job`, the `MIN_PRIORITY` /
   `MAX_PRIORITY` band, and the kwarg into pgqueuer's `Queries.enqueue`
   are gone. The engine applies its own default (`priority = 0`).
2. **Breaking, no shim.** `QueueOptions` has `extra="forbid"`, so a client
   still sending `queue.priority` gets a 422 — the same breaking shape
   ADR 0028 itself established when it nested the knobs.
3. **The engine keeps its column.** `pgqueuer.priority`, its indexes, and
   its claim order are vendored engine internals, untouched — exactly like
   `pgqueuer_schedules` under ADR 0045. Every row now carries the default.
4. **The in-memory backend goes FIFO** (`created_at`, then id) — which is
   what the engine's claim order degenerates to when every priority is
   equal.
5. **Copy stops over-promising retry config.** The landing page's "five
   attempts by default" (and the api-reference / llms.txt "defaults"
   phrasing) implied a per-job policy that `RetryPolicy` does not have.
   The copy now states the fixed policy. If per-job retry policy is ever
   built, it gets advertised first, per the contract principle.
6. **Revival path is git history plus ADR 0028.** If priority returns, it
   returns advertised, and readable back out — not write-only.

## Consequences

- The enqueue API's `queue` object shrinks to `delay_seconds` and
  `dedupe_key`.
- ADR 0032's aside that `MAX_DELIVERY_HOPS` sits "beside `MAX_PRIORITY`"
  now dangles. ADRs are immutable records; tolerated, same as ADR 0043
  after the cron removal.
- `notes/domain-model.md` loses priority from its future-enhancements list
  and closes two of its open questions (priority's fate, the "five
  attempts by default" wording).
- Raw-SQL test helpers keep writing the engine's NOT NULL `priority`
  column; that is engine vocabulary, not product surface.
