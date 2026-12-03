# 0007: Code architecture and libraries

**Status:** accepted (2026-10-24)

**Replaces (old numbering):** ADR 0003 (shield the backend from the queue engine), ADR 0006
(queries and services), ADR 0007 (hexagonal architecture), ADR 0008 (NewType
identifiers), ADR 0010 (context managers for resources), ADR 0013
(testcontainers), ADR 0014 (httpx2), ADR 0015 (orjson), ADR 0019 (no globals,
rich types, no `_` attributes), ADR 0027 (cron schedules), ADR 0045 (remove
cron schedules), ADR 0046 (remove per-job priority). Read them at `a576927`.

## Context

The hosted code was hexagonal throughout. Two output-port families (job store
and queue engine), an in-memory engine for tests and demos, and 21 `Protocol`
classes kept a pure domain apart from FastAPI, pgqueuer, and httpx2. Much of
that existed so the in-memory backend could stand in for Postgres.

The self-hosted product has two programs: a small worker that runs beside the
customer's Postgres and serves the enqueue API, and the portal at
stafett.dev. Enqueue is one route over pgqueuer's own insert, so there is no
queue backend to abstract. The worker should read like a small

tool, not a hollowed-out platform (epic ES). The useful rules from the old
ADRs are the ones about boundaries, types, and libraries, not the layering for
its own sake.

## Decision

**Structure**

1. **The worker and the portal are separate packages** with separate
   composition roots and separate dependency groups. The worker image
   installs only what the worker imports.
2. **The delivery policy stays pure.** Retry decision, backoff, and failure
   reasons import no I/O library: no asyncpg, pgqueuer, httpx2, FastAPI, or
   Pydantic. `tests/test_architecture.py` enforces it.
3. **pgqueuer is reached from one place** in the worker. Engine vocabulary
   (status values, `requeue_jobs`, log rows) does not leak into the policy.
4. **A `Protocol` needs two real implementations.** Keep a port where a
   provider is swappable: email (Resend and its stand-ins), payments
   (deferred). Delete a port that existed only for the in-memory backend.
   Tests use `httpx2.MockTransport` and a real Postgres instead of fakes.
5. **Portal code keeps three roles:** endpoints parse and shape, services own
   the transaction and raise domain errors, query classes do data access on
   a `Connection`. Query and service classes are frozen dataclasses that take
   their dependencies as arguments.
6. **Pydantic stays at the HTTP boundary** of the portal. Inside, types are
   `@dataclass(frozen=True, slots=True)`. Domain errors are custom exception
   classes with the ids as attributes; adapters translate them.

**Types and resources**

7. **Identifiers are `NewType`s**, never bare `str` or `int`. `JobId` wraps the
   engine's `bigint`. The portal has `CustomerId` and a license key id. Wrap
   raw values once, at the boundary.
8. **Rich types over primitives.** Time spans are `timedelta`, never a number
   with a `_seconds` suffix. Instants are aware `datetime`.
9. **No globals.** Dependencies are passed in. Module state is limited to
   immutable constants. Settings are read once at the composition root.
10. **No pseudo-private attributes.** No leading-underscore instance
    attributes. Encapsulate by exposing less.
11. **Resources are entered with `async with` / `with`.** `try/finally` as a
    cleanup device appears only inside a context-manager wrapper.

**Libraries**

12. **`httpx2` for all HTTP**, production and tests. One pooled
    `AsyncClient` per process, never one per job. TLS uses the system trust
    store through `truststore`.
13. **`orjson` for Stafett-owned JSON.** No stdlib `json` on these paths.
    asyncpg connections carry no `json` or `jsonb` codec: pgqueuer passes
    JSON to asyncpg already encoded as text, and a codec would encode it
    again, storing `headers` as a JSON string that `pgq failed` cannot read.
14. **Postgres tests run on real Postgres** through testcontainers: one
    session container, a migrated template database, a clone per test. No
    environment-variable escape hatch. Warnings are errors in the suite.

**Scope**

15. **The advertised surface is the contract.** Do not build a feature the
    docs and site do not advertise, and do not keep a knob nothing reads
    back. Cron schedules and per-job priority were removed under this rule.
    A feature returns only as a modelled, advertised concept.

## Consequences

- The worker has fewer files and fewer indirections. A test of the worker
  needs Docker, because the engine is no longer faked.
- `truststore` matters more on customer infrastructure: a private CA must be
  in the system store, or the worker needs it mounted.
- The outbound `User-Agent` is httpx2's default unless the worker sets one.
  Customers who allowlist on it need to know which.
- The envelope is written by Postgres `jsonb`, not orjson. Byte equality
  across the two encoders is not guaranteed, so tests compare decoded
  values. The signed body is the caller's bytes, as the worker sends them.
- Warnings are fatal, so a dependency bump can fail CI. Fix the warning or
  add a scoped filter with a reason.
- Older code comments cite the replaced ADR numbers. Resolve them at
  `a576927` until the code they sit in is cut or rewritten.

**Amended 2026-12-03:** the portal is deleted (jb). Rules 5 and 6, and the
portal parts of rules 1, 4, and 7, have no code to apply to until a portal
returns.

**Amended 2026-12-03 (D6-Q):** rule 13's `orjson` part is replaced by
pydantic's own JSON (`model_dump_json`, `pydantic_core.from_json`). The part
about asyncpg connections carrying no `json` or `jsonb` codec still holds.
