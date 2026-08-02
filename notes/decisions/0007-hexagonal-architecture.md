# 0007 — Hexagonal Architecture (Ports & Adapters)

**Status:** accepted (2026-08-02)

Adapted from a house ADR-0006. Completes decision 0003 (queue port) and 0006
(queries/services) by naming the overall boundary.

## Decision

Adopt Hexagonal Architecture as the north star. The **inside** (domain) knows
nothing about HTTP, Postgres, httpx, or pgqueuer. The **outside** (adapters)
connects the core to the world through **ports**.

- **Input Port** — interface the core exposes to callers (`JobServicePort`).
- **Output Port** — interface the core uses to reach the world
  (`QueueBackend`, `CallbackClientPort`, later `JobStorePort`).
- **Input Adapter** — FastAPI routers; the `pgq run` worker entrypoint.
- **Output Adapter** — `InMemoryBackend` / `PgQueuerBackend`, the httpx callback
  client, Query classes.

```
                   OUTSIDE
 FastAPI routers ─┐                    ┌─ httpx callback client
 pgq worker ──────┤                    │  (output adapter)
 (input adapters) │                    │
                  ▼                    ▲
        ╔═ JobServicePort ═╗   ╔═ CallbackClientPort ═╗
        ║     INSIDE (domain): JobService, models     ║
        ╚════════╤═════════╝   ╚═══════▲══════════════╝
                 ▼                     │
           ╔═ QueueBackend ═╗ (output port, decision 0003)
              InMemory / PgQueuer
```

Why the pgqueuer worker is an **input adapter**: pgqueuer drives the core by
calling a delivery service; it is not the core. This is what makes "pgqueuer
owns the loop" (the A option) compatible with a pure domain — the engine stays
outside.

## Target layout

```
stafett/
  domain/                 # INSIDE — no imports of adapters/ or pgqueuer/httpx/fastapi
    jobs/
      models.py           # frozen dataclasses
      errors.py
      ports/
        input.py          # JobServicePort, DeliveryServicePort
        output.py         # QueueBackend, CallbackClientPort, (later) JobStorePort
      service.py
  adapters/               # OUTSIDE
    api/                  # fastapi routers, deps, request/response (Pydantic)
    queue/                # memory, pgqueuer
    http/                 # httpx callback client
    persistence/          # Query classes (when Stafett tables exist)
  app.py                  # composition root: wires adapters -> ports
```

## Enforcement

- Cheap lint/test rule: `stafett.domain.*` may not import `stafett.adapters.*`,
  `pgqueuer`, `httpx`, or `fastapi`. Add as a unit test that inspects imports.
- Pydantic only in `adapters/api`; dataclasses inside `domain`.

## Migration (greenfield, but code already exists)

Current tree (`api/`, `queue/`, `delivery/`, `models/`) predates this ADR.
Reshape incrementally, behavior-preserving:

1. Move `models/job.py` request/response (Pydantic) → `adapters/api`; keep pure
   job model in `domain/jobs/models.py` as a frozen dataclass.
2. Extract `JobService` (input port) so endpoints stop calling `QueueBackend`.
3. Make callback delivery a `CallbackClientPort`; httpx becomes its adapter.
4. Move `queue/` → `adapters/queue/`; `delivery/` logic into a domain service
   invoked by both the pgq worker and tests.
5. Add the import-guard test.

Do this before Phase 2 reliability, but keep it a pure reshuffle — no new
features mixed in.

## Consequences

**Positive:** swappable engine/transport; targeted tests for core vs adapters;
clean path to add DLQ/retry without touching HTTP.
**Negative:** more boilerplate; requires discipline to keep `domain` pure.

## Alternatives

- Clean Architecture now — deferred; hexagonal first, structure the inside later.
- Layered — rejected; too easy to bypass the boundary.
- Status quo (endpoints → port directly) — rejected; no service/UoW seam for
  transactions and retries.
