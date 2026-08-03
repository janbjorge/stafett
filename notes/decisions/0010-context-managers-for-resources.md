# 0010 — Manage Resources with Context Managers

**Status:** accepted (2026-08-03)

## Context

Stafett acquires external resources on every delivery path: asyncpg pools, the
direct listener connection, and the pooled `httpx2.AsyncClient`. Cleanup that is
written as ad-hoc `try/finally` at each call site is easy to get wrong (missed
branch, wrong close order, leaked handle on early return) and it buries the
acquire/release pairing in noise.

## Decision

Application code acquires and releases resources with **context managers**
(`async with` / `with`), never hand-rolled `try/finally` at the call site.

- Enter every resource through `async with`. Compose several with
  `contextlib.AsyncExitStack` when their lifetimes are tied together.
- A resource that lacks a context-manager interface gets a thin
  `@asynccontextmanager` wrapper (or `contextlib.aclosing`) so call sites stay
  uniform. asyncpg's raw `Connection` is the current example — reach it through
  `stafett.adapters.persistence.connections.open_connection`.
- `try/finally` is allowed **only** inside such a wrapper definition, where it
  is the mechanism that implements the context manager. It must not appear in
  business logic, adapters, or tests as a cleanup device.

## Consequences

- Acquire/release always pair; early returns and exceptions can't leak handles.
- Cleanup order is the reverse of entry, made explicit by nesting or
  `AsyncExitStack`.
- New resource types add one small wrapper once, then read like every other
  `async with` at the call site.
- Existing `try/finally` cleanup (worker factory, schema install, integration
  test) is refactored to this pattern.
