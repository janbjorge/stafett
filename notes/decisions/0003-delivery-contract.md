# 0003: Delivery contract

**Status:** accepted (2026-10-24)

**Replaces (old numbering):** ADR 0009 (pgqueuer owns the delivery loop), ADR 0012 (delivery
outcomes and retries), ADR 0016 (Standard Webhooks HMAC signing), ADR 0021
(replay attempt numbering), ADR 0031 (delivery copy leads with "typically
once"). Read them at `a576927`.

## Context

The worker runs beside the customer's Postgres. A job reaches the queue
through `stafett.enqueue()` inside the customer's transaction (ADR 0004), and
the worker pushes it to the URL in the envelope. What happens between the
queue row and the destination is the product: outcomes, retries, the
dead-letter queue, replay, and signing. These rules held under the hosted
relay and hold unchanged now. Only the job id and the owner of the signing
secret moved.

## Decision

1. **pgqueuer owns the delivery loop.** The worker is a pgqueuer process. It
   owns dequeueing, concurrency, heartbeats, and the job lifecycle. Its
   `stafett.deliver` entrypoint decodes the envelope and calls
   `DeliveryService.deliver`. Stafett does not rebuild a worker loop.
2. **Stafett owns HTTP outcome policy.** The pure domain classifies each
   attempt as `delivered`, `retry`, or `dead`:
   - `2xx` is delivered.
   - Transport failures, timeouts, `429`, and `5xx` retry while attempts
     remain.
   - Any other non-`2xx` is dead immediately.
   - A retryable result on the final attempt is dead.
   The worker adapter turns only `retry` into pgqueuer's
   `RetryRequested(delay=...)`. Engine types stay out of the domain.
3. **Backoff is global, exponential, and capped.** Maximum attempts, initial
   delay, maximum delay, and multiplier are worker settings. There is no
   per-job retry policy.
4. **A dead delivery must raise.** The entrypoint raises
   `DeliveryExhaustedError` and the worker registers it with
   `on_failure="hold"`. That parks the row as `failed` with its envelope
   intact: the engine's hold is the DLQ. An entrypoint that returns normally
   tells the engine the job succeeded.
5. **Failure reasons are fixed strings.** `HTTP <code>`, `timeout`,
   `connect error`, `unsafe url`, `unknown envelope version`. One function
   maps an outcome to its reason, and retry and DLQ both use it. Reasons
   never contain the URL, headers, or payload.
6. **Every attempt is signed with Standard Webhooks.**
   - Use the official `standardwebhooks` library. Never hand-roll HMAC.
   - Encode the body with orjson in the HTTP adapter, sign those bytes, and
     send them with `content=`, never `json=`. Never sign a different
     serialization than the one sent.
   - `webhook-id` is the engine `bigint` job id. It is stable across
     retries and replays because requeue updates the row in place.
   - `webhook-timestamp` is per attempt, in Unix seconds.
   - Signing headers always override any `webhook-*` header in the envelope.
   - `STAFETT_SIGNING_SECRET` (`whsec_…`) lives in the worker's
     environment, held by the customer. It is never stored in the database,
     so database read access cannot forge a delivery.
   - Golden vectors from the Standard Webhooks tests lock the wire format.
7. **Replay resets the budget, never the history.** `stafett.replay()` uses
   pgqueuer's `requeue_jobs` statement on a `failed` row. That resets the
   engine's per-row counter, so a replayed job gets a fresh retry budget and
   backoff restarts from the initial delay (`Job.cycle_attempts`). The
   attempt count users see comes from the append-only `pgqueuer_log` and
   only ever climbs (`Job.attempts`). Anything reasoning about the budget
   uses `cycle_attempts`. Bulk replay reports an outcome per job instead of
   aborting.
8. **Delivery is at-least-once.** An attempt the worker cannot verify, such
   as a timeout or a dropped connection after the request went out, is
   retried rather than dropped. Copy leads with "typically once" and keeps
   the term "at-least-once":

   > Deliveries typically arrive exactly once. When an attempt fails in a
   > way Stafett cannot verify (a timeout, a dropped connection after the
   > request went out), we retry rather than risk losing the job, so the
   > same job can occasionally arrive more than once (at-least-once).
   > Dedupe on `webhook-id` when repeats matter.

   Never claim exactly-once. Over HTTP push the only choices after an
   ambiguous failure are retry or drop.

## Consequences

- pgqueuer's dequeue, crash recovery, and retry machinery are reused rather
  than rebuilt.
- Destinations must be idempotent. `webhook-id` is the key that makes
  repeats harmless, and any Standard Webhooks library verifies the
  signature.
- Successful attempts carry no HTTP facts in the log: pgqueuer writes no
  reason on success. Add a `stafett.deliveries` table only if users ask for
  status codes or latency on success.
- Every delivery path keeps a test: retry, backoff, signature, DLQ, and
  replay, including the end-to-end fail, retry, DLQ, replay, deliver path
  against real Postgres.
- Per-job retry policy, jitter, `Retry-After`, per-destination secrets, and
  key rotation remain possible follow-ups, not commitments.
