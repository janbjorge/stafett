# 0008 — NewType for domain identifiers

**Status:** accepted (2026-08-02)

## Context

`JobId` and `TenantId` were bare aliases (`JobId = uuid.UUID`, `TenantId = str`).
Aliases are invisible to the type checker: a raw `str` passes anywhere a
`TenantId` is expected, and a `JobId` and a random `uuid.UUID` are
interchangeable. With multi-tenant isolation (ADR 0004) riding on `tenant_id`,
a mixed-up identifier is a data-leak class of bug, not a style nit.

## Decision

Use `typing.NewType` for domain identifiers:

```python
JobId = NewType("JobId", uuid.UUID)
TenantId = NewType("TenantId", str)

def new_job_id() -> JobId:
    return JobId(uuid.uuid4())
```

- Construct explicitly at boundaries: `TenantId("default")`, `JobId(uuid4())`.
- Generate ids via `new_job_id()`, never a bare `uuid.uuid4()` default.
- No runtime cost — `NewType` is a zero-overhead identity at runtime; the
  wrapping exists only for mypy.

## Consequences

**Positive**
- mypy rejects passing a plain `str`/`uuid.UUID` where a domain id is required,
  and rejects swapping `JobId` for `TenantId`.
- Intent is explicit at construction sites (adapters wrap raw inputs).

**Negative**
- Adapters must wrap raw values (`TenantId(row["tenant_id"])`). Accepted: that
  wrap is exactly the validation boundary we want.

## Scope

Applies to identifier types in `stafett.domain`. Extend to future ids
(`DeliveryAttemptId`, etc.) as they appear. Not for general value types that
already have their own dataclass/model.

## Alternatives considered

- **Bare aliases** — rejected; no checker enforcement (the status quo bug).
- **Frozen dataclass / `@dataclass` wrapper per id** — heavier, needs unwrapping
  before driver/serialisation calls; NewType stays a `uuid.UUID`/`str` at
  runtime so it drops straight into asyncpg and Pydantic.
- **Pydantic `constr`/branded types** — pulls Pydantic into the domain, which
  ADR 0007 forbids.
