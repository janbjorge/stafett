# 0006 — Queries and Services

**Status:** accepted (2026-08-02)

Adapted from a house ADR-0005. Stafett is greenfield, so this is the pattern
new code follows from the start — no strangler-fig migration of legacy mess.

## Context

We need consistent seams between HTTP, business logic, and data/engine access
before Phase 2 reliability work lands. Stafett has **two** external stores, not
one: our own job/status/DLQ tables, and the pgqueuer engine. So "data access"
splits into more than a single repository.

## Decision

Three roles, named the same everywhere:

- **Endpoints** — HTTP only: parse request, call a service, shape response.
- **Services** — business logic + unit of work. Own transaction boundaries.
- **Queries** — pure data access on a **`Connection`**, not a pool.

### Query classes

- `@dataclass`, hold `con` and required context (`tenant_id`).
- Accept a `Connection`; the caller/service manages acquisition.
- Inputs: basic types or frozen dataclasses. **No Pydantic inside.**
- Return frozen dataclasses / domain `NewType`s, never raw driver rows.
- Organize by domain (`JobQueries`, later `DlqQueries`).

Stafett note: `JobQueries` only appears once we have Stafett-owned tables (job
status, delivery attempts, DLQ). Until then the queue **engine** is reached via
the `QueueBackend` output port (decision 0003), not a Queries class. Don't force
a Queries layer before there's a table to query.

### Service classes

- `@dataclass`, accept a `Pool` (and other deps), plus `tenant_id`.
- Instantiate Query classes inside methods with the acquired connection.
- Manage transactions explicitly; a method succeeds or fails as a unit ("UoW").
- Raise **domain** errors (`errors.py`), not `HTTPException`.
- Schedule side effects (enqueue delivery) after commit where possible.

### FastAPI dependencies

- One `deps.py` per service; inject the **service**, not queries.
- Endpoints translate domain errors → HTTP (inline or global handler).

### Boundary types

Pydantic lives **only** at the API edge (request/response). Services and queries
use frozen dataclasses. Response models get `from_result()` converters.

## Stafett adaptations (vs the source ADR)

- `organization_id` → **`tenant_id`** (decision 0004).
- Drop EventProducer / blob / dual-auth deps — out of scope.
- No legacy `Queries` base class to migrate; start clean.
- Two output-port families: **job store** (our tables, via Queries) and **queue
  engine** (pgqueuer, via `QueueBackend`). Keep them separate.

## Consequences

- Endpoints stop talking to `QueueBackend` directly — they go through a service.
- Clear transaction ownership before retries/DLQ arrive.
- Slightly more files (`service.py`, `deps.py`, `errors.py`) per domain.
