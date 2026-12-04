# 0004: pgqueuer owns queue state, and the HTTP API is the contract

**Status:** accepted (2026-10-24)

**Replaces (old numbering):** ADR 0011 (layered request size limits), ADR 0028 (nest queue
knobs under `queue`), ADR 0029 (destination field is `url`), ADR 0030 (queue
backend stays pgqueuer), ADR 0036 (pgqueuer owns queue state). Read them at
`a576927`.

## Context

Apps enqueue by calling the HTTP API of a Stafett container that runs on the
customer's infrastructure, against the customer's Postgres (ADR 0001). Our
schema lives in a database we cannot wipe, and our API is called by code we
never see. The hosted `stafett_jobs` ledger existed for tenancy, UUID ids,
rate windows, and the change feed. None of those survive.

pgqueuer already ships operator tooling: `pgq failed`, `pgq requeue`,
`pgq stale`, the `pgq web` dashboard (with requeue and cancel), and an MCP
server. Stafett does not rebuild them.

## Decision

1. **pgqueuer on Postgres is the only queue engine.** No Redis, no second
   stateful system. Pin pgqueuer (`>=1.6`). Redis was evaluated and rejected
   in old ADR 0030.
2. **pgqueuer installs and upgrades its own schema.** Stafett ships no SQL
   for the engine. `pgq upgrade`, run with `PGQUEUER_SCHEMA=stafett` and
   `PGQUEUER_CHANNEL=stafett_ch_pgqueuer`, creates the schema on an empty
   database and converges an older one onto the pinned release. It holds its
   own advisory lock and is a no-op when nothing changed. The Helm chart runs
   it in an init container; compose runs it as a one-shot service before the
   worker.
   - Every object lives in schema `stafett`, so a customer's own pgqueuer in
     `public` does not collide.
   - The NOTIFY channel is database-global, so it is always set explicitly
     to `stafett_ch_pgqueuer`, for both the install SQL and the worker.
3. **Stafett owns no job state.** There is no Stafett job table. The engine
   `bigint` id is the job id. Status, attempts, `execute_after`, the dedupe
   key, and the delivery request live in the engine's tables. Status is
   derived at read time: a live queue row wins, otherwise the newest log row
   decides. Never add a column that restates engine state.
4. **The delivery request is a versioned envelope** in the queue payload:
   `{"v": 3, "msg_id": …, "url": …, "payload": "…", "headers": {…}}`.
   `payload` is the caller's request body as UTF-8 text, sent byte for
   byte; the caller owns its encoding (decided 2026-11-03, replacing the
   JSON `payload` of v1 and the `body` of v2). `msg_id` is a UUID minted at
   enqueue and sent as `webhook-id`: engine
   ids restart per database, so two installs posting to one receiver would
   collide in its dedupe store (ADR 0003). pgqueuer's own
   `headers` column stays NULL. The worker decodes strictly and drops
   unknown keys. An unknown `v` is dead on the first attempt with reason
   `unknown envelope version`, never retried forever. The version matters
   because replicas of different versions share one queue during a rolling
   upgrade.
5. **The HTTP API is the public contract, versioned.** The MVP keeps the
   existing routes, single-tenant:
   - `POST /enqueue` takes the payload as its raw body and the rest as
     request headers: `Stafett-Url` (required), `Stafett-Delay-Seconds`,
     `Stafett-Dedupe-Key`, and `Stafett-Header-<name>` for each header to
     send. The request's `Content-Type` is sent as the delivery's. It
     returns `202 {id, status, status_url}`. (Changed 2026-11-03 from a JSON
     body; pre-alpha, so edited in place.)
   - `GET /jobs/{job_id}` returns the derived status and attempt count.
   - `DELETE /jobs/{job_id}` cancels a queued job.
   - `GET /healthz`.
   Breaking a field or a status code needs a new version, not an edit.
   Replay and bulk inspection are pgqueuer's tools, not Stafett routes.
6. **`202` means committed.** The handler writes the queue row and the
   `queued` log row with pgqueuer's own enqueue (`Queries.enqueue`), in one
   transaction that commits before the response is sent. The status code
   reports the outcome of that commit:
   - `202`: committed; the job will be delivered at least once.
   - `409`: a job with this `dedupe_key` is already queued or in flight.
   - `422`: the request breaks a limit (rule 7); nothing was written.
   - `503`: the database is unavailable or the commit failed; nothing was
     written, and the caller retries.
7. **Limits are checked before the write.** `url` is `http` or `https` and
   at most 2048 characters; the body at most 1 MiB (1,048,576 bytes) and
   valid UTF-8; at most 50 headers to send, each value at most 4096 bytes;
   headers HTTP cannot carry are rejected (ADR 0005); an unknown or repeated
   `Stafett-*` request header is rejected. Unsafe-destination checks, when
   `STAFETT_BLOCK_PRIVATE_URLS` is on, run in the worker, where DNS
   resolves.
8. **The destination argument is `url`.** Stafett pushes to any endpoint:
   the customer's app or a third-party API. Credentials for a third-party
   API go in `headers`.
9. **No authentication in the MVP; opt-in later.** The API trusts its
   network. Auth arrives as configuration that is off by default, so an
   install that never sets it keeps working unchanged. The handler takes
   the caller through one dependency, so adding auth touches one place.
   Until then the docs tell users to keep the port off the public internet.
10. **No Stafett migration runner.** Customer databases cannot be wiped, so
    schema changes go through pgqueuer's upgrade, never a hand-written file.
    `stafett-worker setup` runs it in process with the schema and channel
    set in code (decided 2026-10-24). The Helm init container and the compose
    one-shot run `setup`; runtime pods need no DDL rights and refuse to
    start until it has run. Should Stafett ever own a table again, `setup`
    creates it with idempotent
    `IF NOT EXISTS` statements, never a numbered file.

## Consequences

- One owner per fact: the engine. Stafett adds at most usage and worker
  heartbeat tables (E3), never a job table.
- Successful jobs leave the queue table. After that, `pgqueuer_log` is the
  only history, and intermediate attempts carry only a reason string.
- Upgrading pgqueuer means bumping the pin, reading `pgq upgrade --plan`
  against the previous release's schema, and passing the delivery tests.
  The customer's next `helm upgrade` applies the delta.
- Callers in any language need only an HTTP client.
- Enqueue is not atomic with the caller's own writes (ADR 0001). SQL enqueue
  inside the caller's transaction may come later as an addition.
- `pgq web` renders the full envelope, including headers that may carry
  third-party credentials, and its basic auth is off unless
  `PGQUEUER_WEB_USER` and `PGQUEUER_WEB_PASSWORD` are both set. The docs say
  to set both.
- Queue knobs are `Stafett-*` request headers, so the body is only the
  payload. There is no per-job priority.

**Amended 2026-12-03 (D6-B):** The HTTP API is `POST /enqueue` and
`/healthz` only. Job status comes from pgqueuer's `pgq` tools. Stafett has
no cancel, and `pgq` has none either.

**Amended 2026-12-03 (D6-D):** rule 7 no longer applies to unsafe-destination
checks. `STAFETT_BLOCK_PRIVATE_URLS` is removed, and the worker checks no
destination. Egress control is the platform's job.

**Amended 2026-12-03 (D6-C):** The `Stafett-Delay-Seconds` request header is
removed. It is scheduling, not delivery. `POST /enqueue` always queues the job
to run now.

**Amended 2026-12-04:** The enqueue app mounts pgqueuer's dashboard router at `/dashboard` and its metrics router at `/metrics`, without auth for now (jb). Inspection, replay, and cancel are the dashboard's; the docs no longer teach `pgq`. The OpenAPI schema stays `POST /enqueue` and `/healthz`.
