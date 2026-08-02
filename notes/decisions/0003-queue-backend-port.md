# 0003 — Shield the backend from any queue engine

**Status:** accepted (2026-08-02)

## Decision

Stafett's API and domain never import pgqueuer. All queue access goes through a
`QueueBackend` port (Protocol). pgqueuer lives behind one adapter.

```
API → domain → QueueBackend (port)
                     ├── PgQueuerBackend   (prod)
                     └── InMemoryBackend    (tests / demo)
```

## Rules

- Only the adapter imports pgqueuer. A lint/test guards this.
- Job IDs, statuses, retry, backoff, HMAC, DLQ, tenant_id are **Stafett** models,
  not pgqueuer concepts leaked upward.
- Start the port minimal — only what the vertical slice needs
  (`enqueue`, `get`). Add `claim`/`complete`/`retry` when delivery needs them.
  No speculative generic abstraction.

## Why

- The engine is an implementation detail; we may replace or supplement pgqueuer.
- Keeps dedicated-vs-shared hosting a deployment concern, not a code change.
- Testability: in-memory backend, no Postgres in unit tests.
