# 0012: Delivery Outcomes and Retries

**Status:** accepted (2026-08-03)

## Context

ADR 0009 gives pgqueuer ownership of the delivery loop, but Stafett still needs
product-level rules for deciding which callback results should retry, when a job
is dead, and what delivery history customers can inspect. Importing pgqueuer's
retry exception into the domain would violate the adapter boundary.

## Decision

Stafett's pure domain classifies each attempt as `delivered`, `retry`, or `dead`.
The pgqueuer input adapter translates only the `retry` outcome into
`RetryRequested(delay=...)`; pgqueuer remains responsible for re-queueing,
incrementing attempts, and setting the next execution time.

Outcomes map as follows:

- `2xx` is delivered.
- Transport failures, timeouts, `429`, and `5xx` retry while attempts remain.
- Other non-`2xx` responses are dead immediately.
- A retryable result on the final configured attempt is dead.

Backoff is exponential and capped. Its maximum attempts, initial delay, maximum
delay, and multiplier are global `STAFETT_*` settings. `POST /enqueue` does not
accept per-job retry overrides; that surface is deferred until demand proves it
useful.

The `dead` status is the Stafett DLQ.

> **Amended by ADR 0036 (2026-08-09).** The attempt log was a separate
> `stafett_delivery_attempts` table holding one idempotent row per attempt:
> disposition, HTTP status, sanitized transport-error type, latency, and a
> byte-capped response snippet. That table is gone. Attempt history is read from
> `pgqueuer_log`, which the engine writes as it runs each attempt, and the DLQ
> is the engine's own `failed` hold. The response snippet is no longer persisted
> at all, and status code and latency survive only for a job's final attempt
> (`stafett_jobs.last_*`). Payloads, callback URLs, headers, and signing secrets
> are still never copied into the attempt log.

## Consequences

- Stafett owns HTTP policy while pgqueuer owns queue mechanics.
- Delivery remains at-least-once; consumers must make callbacks idempotent.
- Operators tune one retry policy for the deployment. Per-job policy, jitter,
  and `Retry-After` support remain possible follow-ups.
- Jobs in `dead` can be listed and replayed by the later admin API without a
  second DLQ storage model.
- Unexpected worker bugs are still held by pgqueuer (`on_failure="hold"`) rather
  than being mistaken for customer callback failures.
