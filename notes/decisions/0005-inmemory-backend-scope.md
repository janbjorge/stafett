# 0005 — InMemoryBackend is tests/demo only

**Status:** accepted (2026-08-02)

## Decision

`InMemoryBackend` is for unit tests and an optional ephemeral demo /
playground. It is **not** the free product tier.

The free tier uses the shared free-users Postgres (see 0004).

## Why

InMemory cannot survive process restart / Fly `auto_stop`, cannot give
at-least-once + retry/DLQ, cannot share state across machines, and loses
`GET /jobs/{id}` after a crash. Free users still expect "enqueue and walk away",
so durability is required. Demo mode must label jobs as ephemeral.
