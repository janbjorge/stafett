# 0044: Observability Is Logfire, and It Never Carries Customer Data

**Status:** accepted (2026-08-10)

Supersedes the "OpenTelemetry / Prometheus export — deferred" line in Phase 3
of `notes/roadmap.md`.

## Context

A delivery crosses two processes. `POST /enqueue` lands in the API, the job
sits in pgqueuer's tables, and the attempt happens later in the `pgq run`
worker. Until now nothing joined those halves: the API log says a job was
accepted, the worker log says an endpoint returned 502, and correlating them
means matching a job id by hand across two log streams. "Why did tenant X's
job take four minutes" was not answerable without a Postgres session.

`logfire[system-metrics]` has been a dependency for a while and no code used
it. pgqueuer 1.3 closed the interesting half of the gap upstream: it ships a
tracing port (`pgqueuer/ports/tracing.py`) with a first-party Logfire adapter
that writes trace context into the job's `headers` column on enqueue and
attaches it again on dequeue. Producer and consumer spans join with no glue
from us.

The obstacle is not wiring, it is data. Stafett handles three things that must
never leave the deployment: the customer's payload, the destination URL (which
routinely carries a token in its query string), and the forward `headers` map
(which is where a customer puts credentials for a third-party API). A magic
login link is a fourth, and it travels in a query string too. Off-the-shelf
instrumentation records all four by default or by accident.

## Decision

Logfire is the observability backend for both processes. Telemetry is opt-in
per process and carries no customer data.

1. **`LOGFIRE_TOKEN` is the switch.** `configure_observability()` in
   `adapters/observability.py` returns False and does nothing when the
   variable is absent, so tests, `create_app()`, a laptop, and the in-memory
   preview pay nothing and export nothing. Service name and version are set in
   code (`stafett-api`, `stafett-worker`); environment comes from
   `LOGFIRE_ENVIRONMENT` so one image serves dev, preview, and production.

2. **Configuration happens per process, at import.** The API configures at
   import of `stafett.app`, which under gunicorn happens inside each worker
   after the fork. **Gunicorn must never run with `--preload`**: that moves the
   import into the arbiter and leaves every worker unconfigured. The worker
   configures at the top of `worker_factory()`, before the pool and the
   delivery client exist.

3. **The pgqueuer Logfire tracer is installed in both processes**
   (`set_tracing_class(LogfireTracing())`). The API is the producer, so
   without it there is no context in the job headers for the worker to attach
   to, and the delivery span has no parent.

4. **Endpoint arguments are never recorded.** `instrument_fastapi` is wired
   with a `request_attributes_mapper` that discards `values` wholesale and
   keeps only the field paths and error types of a rejected request. The
   arguments to `POST /enqueue` are exactly the destination, the headers, and
   the payload; scrubbing cannot save us here, because it matches attribute
   names and these are legitimate field names.

5. **`/login/verify` is excluded from instrumentation entirely**, along with
   `/health`, `/static/`, and `/events/`. The login route carries a live token
   in its query string, and a server span records the full URL. The other
   three are noise, except `/events/`, which is worse than noise: the SSE feed
   stays open for as long as a dashboard tab does, and a span that ends with
   the tab is a span that never exports.

6. **httpx is never auto-instrumented, and telemetry never leaves with a
   delivery.** Two independent reasons, both measured against a real server
   rather than argued from the docs:

   - It injects `traceparent` into every outbound request. A delivery goes to
     an address the customer chose, so that hands our internal trace and span
     ids to an arbitrary third party on every attempt.
   - It records the destination URL in full, and `http.url` / `url.full` /
     `url.query` are in Logfire's `SAFE_KEYS`, which scrubbing never touches.
     A `request_hook` that rewrites the attribute does not fix it: one request
     produces two nested spans, the hook reaches only the outer one, and the
     inner span keeps the query string. Per-client instrumentation behaves the
     same as global.

   Nothing replaces it. The delivery path stays free of telemetry code: an
   attempt appears in a trace as pgqueuer's `Processing job` span, with the
   job id, the entrypoint, and a duration, and **that is all a trace says
   about it**. What happened to the attempt — status code, transport error,
   whether it retried or died — is in the attempt history and the DLQ, which
   is where it has always been and where the dashboard reads it from.

   This is a real gap, not a technicality: pgqueuer catches `RetryRequested`
   and every other exception *inside* its own span (`pgqueuer/core/qm.py:494`
   opens `trace_context`, and the `try` sits within it), so nothing propagates
   out and Logfire's automatic exception recording never fires. A failed
   delivery and a successful one look alike in the trace. Closing that means
   `record_exception` / `set_level` on the current span, from the one place
   that holds the classified outcome — the worker entrypoint in
   `adapters/queue/pgqueuer_worker.py`, not the transport adapter, which only
   ever sees an `httpx2.HTTPError` and does not know what it will become.
   Deliberately not done here.

   The same rule applies inbound: instrumentation reads requests and writes
   nothing back, so no trace id appears in a response header either.
   `tests/test_observability.py` holds both directions.

7. **asyncpg is instrumented, with `capture_parameters` left off** (the
   default). Statements are recorded, values are not — which is safe precisely
   because every query in the repo is parameterized and its SQL is a
   triple-quoted literal.

8. **Incoming trace context is accepted.** Logfire's default extracts a
   `traceparent` from an inbound request, so a customer who traces their own
   system sees their span, our enqueue, and our delivery attempt in one trace.
   The cost is that a client can attach itself to a trace of its choosing.
   Trace ids authorize nothing, and turning extraction off is not an option:
   `distributed_tracing=False` also disables `attach_context`, which is how
   the pgqueuer tracer joins the worker's span to the enqueue that caused it.

9. **No sampling configured.** At pre-alpha volume there is nothing to sample,
   and the knob (`LOGFIRE_TRACE_SAMPLE_RATE`) is head sampling, which is the
   one that survives a process boundary. Logfire's tail sampling
   (`SamplingOptions.level_or_duration()`) is per process and would tear the
   API span off the worker span, so it is not an option here without giving up
   the thing this ADR exists to build.

## Consequences

- One new module, `backend/src/stafett/adapters/observability.py`, and two
  call sites (`app.py`, `adapters/queue/pgqueuer_worker.py`). `logfire` gained
  the `asyncpg` and `fastapi` extras.
- `tests/test_observability.py` is the executable half of the rules above:
  a valid request records none of its arguments, a rejected one records where
  it failed but not what it sent, `/login/verify` is excluded, a delivery
  carries no trace headers to its destination, and an instrumented response
  carries none back to the caller. Adding `logfire.instrument_httpx()` fails
  the delivery test, which is the point.
- No file on the delivery path imports logfire or opentelemetry. The only
  telemetry code outside `adapters/observability.py` is the two call sites
  that configure it.
- A local deployment stays silent. Nothing about the local stack, the test
  suite, or the Fly in-memory preview changes until `LOGFIRE_TOKEN` is set.
- Logfire becomes a data processor the moment a token is set on a deployment
  with real customers. Span attributes are the metadata described here and no
  payload, but the GDPR notes (`notes/gdpr.md`) need it listed as a
  subprocessor, and the region (Logfire runs a separate EU instance) is a
  decision to make before alpha, not after.
- Open, and deliberately not fixed here: the `pgqueuer_log` attempt history in
  Postgres remains the record of what happened to a job. Traces are for
  latency and causation, not for accounting, and nothing reads them back.
- The double-span behaviour in point 6 looks like an upstream bug in
  `opentelemetry-instrumentation-httpx` 0.65b0 (the hook reaches one layer of
  two). If it is fixed, auto-instrumenting httpx becomes an option again and
  the hand-set attributes in `HttpxCallbackClient` could go.
