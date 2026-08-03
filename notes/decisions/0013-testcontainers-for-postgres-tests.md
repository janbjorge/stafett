# 0013 — Testcontainers for Postgres Tests

**Status:** accepted (2026-08-03)

## Context

The pgqueuer and persistence adapters can only be trusted against a real
Postgres: `LISTEN/NOTIFY`, `FOR UPDATE SKIP LOCKED`, JSONB, and the delivery
loop all behave differently under a fake. The first integration tests gated on a
`STAFETT_TEST_DATABASE_URL` env var and skipped when it was absent, so the real
delivery paths were silently unexercised on a fresh clone and in most local runs.
They also hand-rolled setup — install schemas, `clear_queue`, `TRUNCATE` — which
leaks state between tests and duplicates work.

pgqueuer's own suite solves this with `testcontainers`: a session Postgres
container, a migrated template database, and a per-test clone via
`CREATE DATABASE ... TEMPLATE`.

## Decision

Manage Postgres for the test suite with **testcontainers**, mirroring pgqueuer's
`test/conftest.py`. Fixtures live in `backend/tests/conftest.py`:

- `postgres_container` (session): starts `postgres:17` tuned for ephemeral speed
  (`fsync=off`, `synchronous_commit=off`, data dir on tmpfs) and waits on
  Docker's own `pg_isready` healthcheck. `POSTGRES_VERSION` overrides the tag.
- `migrated_db` (session): creates a template database and installs the pgqueuer
  schema plus Stafett migrations once.
- `dsn` (function): clones a fresh database from the template per test and drops
  it afterwards, giving each test full isolation with no manual truncation.

Integration tests take the `dsn` fixture; the `STAFETT_TEST_DATABASE_URL` gate,
skips, and hand-rolled schema/clear/truncate setup are removed. The container is
always started from the fixtures — there is no env-var escape hatch to an
external server, so every environment exercises the same setup path.

## Consequences

- Integration tests run by default wherever a Docker daemon is available; the
  real delivery, retry, and DLQ paths are no longer silently skipped.
- Per-test template clones remove cross-test state bleed and the truncation
  boilerplate.
- Tests now require a Docker daemon; document this for contributors and CI.
- `testcontainers` is a dev-only dependency; it never ships in the runtime image.

## Notes

On `testcontainers` 4.15 the container's tmpfs mount is set by assigning
`container.tmpfs[path] = "rw,size=1g"` directly: passing `tmpfs=` to the
constructor collides with the internal `create(tmpfs=...)` call, and
`with_tmpfs_mount(size="1g")` stores a bare size that Docker rejects as an
invalid tmpfs option.
