# 0004: pgqueuer owns queue state, and the SQL contract is a public API

**Status:** accepted (2026-10-24)

**Replaces (old numbering):** ADR 0011 (layered request size limits), ADR 0028 (nest queue
knobs under `queue`), ADR 0029 (destination field is `url`), ADR 0030 (queue
backend stays pgqueuer), ADR 0036 (pgqueuer owns queue state). Read them at
`a576927`.

## Context

Enqueue is now SQL inside the customer's own transaction. That is the moat:
no hosted relay can commit a delivery atomically with the order it belongs
to. It also means our schema lives in a database we cannot wipe, and our
functions are called by code we never see. The hosted `stafett_jobs` ledger
existed for tenancy, UUID ids, rate windows, and the change feed. None of
those survive.

## Decision

1. **pgqueuer on Postgres is the only queue engine.** No Redis, no second
   stateful system. Pin pgqueuer (`>=1.6`). Redis was evaluated and rejected
   in old ADR 0030: it brings back the dual write that transactional enqueue
   exists to remove.
2. **The engine's schema is vendored.** Generate it with
   `PGQUEUER_SCHEMA=stafett PGQUEUER_CHANNEL=stafett_ch_pgqueuer uv run
   --frozen pgq sql install` and keep it verbatim between markers. Regenerate,
   never hand-edit. The vendored DDL is exempt from house SQL rules.
   - Every object lives in schema `stafett`, so a customer's own pgqueuer in
     `public` does not collide.
   - The NOTIFY channel is database-global, so it is always set explicitly
     to `stafett_ch_pgqueuer`, for both the install SQL and the worker.
3. **Stafett owns no job state.** There is no Stafett job table. The engine
   `bigint` id is the job id. Status, attempts, `execute_after`, the dedupe
   key, and the delivery request live in the engine's tables. Status is
   derived in views: a live queue row wins, otherwise the newest log row
   decides. Never add a column that restates engine state.
4. **The delivery request is a versioned envelope** in the queue payload:
   `{"v": 1, "url": …, "payload": …, "headers": {…}}`. pgqueuer's own
   `headers` column stays NULL. The worker decodes strictly and drops
   unknown keys. An unknown `v` is dead on the first attempt with reason
   `unknown envelope version`, never retried forever.
5. **The SQL contract is a public API, versioned like an HTTP API.**
   - `stafett.enqueue(url, payload, delay, dedupe_key, headers) RETURNS
     bigint`
   - `stafett.replay(job_id) RETURNS boolean`, failed rows only
   - `stafett.cancel(job_id) RETURNS boolean`, queued rows only
   - views `stafett.jobs`, `stafett.dead`, `stafett.attempts`
   Breaking a signature or a view column needs a new version, not an edit.
6. **`enqueue` mirrors pgqueuer's own insert.** It writes the queue row and
   the `queued` log row in one statement, like `build_enqueue_query`. A
   contract test enqueues once through SQL and once through Python and
   compares the rows, with envelopes compared decoded. That test gates every
   pgqueuer upgrade.
7. **Invalid input raises. Only a dedupe conflict returns NULL.**
   - A dedupe conflict uses pgqueuer's skip arbiter clause and returns NULL.
     A unique violation would roll back the caller's business transaction.
   - Anything else invalid raises, so the caller's bug fails their
     transaction loudly.
   - Limits: `url` is `http` or `https` and at most 2048 characters;
     `payload` at most 1 MiB (1,048,576 bytes); at most 50 headers, each
     value at most 4096 bytes; reserved and denied header names are
     rejected (ADR 0005).
   - The SQL check is scheme and length only. Unsafe-destination checks
     stay in the worker, where DNS resolves.
8. **The destination argument is `url`.** Stafett pushes to any endpoint:
   the customer's app or a third-party API. Credentials for a third-party
   API go in `headers`.
9. **Functions are `SECURITY DEFINER` with
   `SET search_path = stafett, pg_temp`.** Access is Postgres `GRANT`:
   - `stafett_worker` owns the schema and is the worker's role.
   - `stafett_enqueuer` gets `EXECUTE` on `enqueue` and nothing on the
     tables.
   - `stafett_operator` gets `SELECT` on the views and `EXECUTE` on
     `replay` and `cancel`.
   Roles are `NOLOGIN` and created only if missing, because managed
   Postgres may restrict `CREATE ROLE`.
10. **Migrations are numbered and append-only from here.** Customer
    databases cannot be wiped, so editing an applied file is banned. The
    runner holds `pg_advisory_lock`, records versions in
    `stafett.schema_version`, applies each missing file in its own
    transaction, and refuses a database newer than the image. A pgqueuer
    upgrade ships as our own numbered file.

## Consequences

- One owner per fact: the engine. Stafett adds functions, views, roles, and
  `stafett.usage`, never a job table.
- Successful jobs leave the queue table. After that, `pgqueuer_log` is the
  only history, and intermediate attempts carry only a reason string.
- Upgrading pgqueuer means regenerating the DDL, reading `pgq sql upgrade`,
  shipping a numbered migration, and passing the contract test.
- Callers in any language need no client library. The cost is that our SQL
  surface is as hard to change as an HTTP API.
- Queue knobs are SQL arguments with defaults (`delay`, `dedupe_key`), so the
  JSON nesting rule of old ADR 0028 has nothing left to govern. There is no
  per-job priority.
