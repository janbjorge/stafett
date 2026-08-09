# 0040: Primary keys are single-column, never a tuple

**Status:** accepted (2026-08-09)

## Context

ADR 0038 adopted the Postgres wiki's "Don't Do This" list and settled every
*type* question in the schema. It says nothing about key *shape*, and the wiki
does not either — composite primary keys are not a Postgres mistake, they are a
modelling choice, so the choice has to be made here.

The schema has one table where the choice is live.
`stafett_tenant_usage` (`0001_schema.sql:386`) is a month-to-date meter read and
written by `(tenant_id, period)` and by nothing else. The obvious shape is
`PRIMARY KEY (tenant_id, period)`; it currently carries a generated `id` plus a
`UNIQUE (tenant_id, period)` constraint instead, which a reviewer already
flagged as dead weight. It is not dead weight — it is the rule — but the rule
was unwritten, which is why it read as an accident.

Every other Stafett table already has a single-column key, so this ADR costs
nothing today and exists for the next table that arrives with a natural pair:
a per-tenant setting keyed by `(tenant_id, key)`, a daily rollup keyed by
`(tenant_id, day)`, a per-job header keyed by `(job_id, name)`.

## Decision

**A primary key is one column. Never a tuple.**

The key is one of two things:

- a client-generated `UUID`, where the domain mints the identifier before the
  row exists (ADR 0008) — `stafett_jobs`, `stafett_api_tokens`,
  `stafett_accounts`, `stafett_login_tokens`, `stafett_schedules`;
- a `BIGINT GENERATED ALWAYS AS IDENTITY`, where the row has no domain
  identifier and nothing outside the database needs to name it —
  `stafett_tenant_usage`. Identity, never `serial` (ADR 0038, item 6).

Whatever combination of columns actually makes a row unique becomes a **named
`UNIQUE` constraint**, not the primary key:

```sql
CREATE TABLE stafett_tenant_usage (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    period DATE NOT NULL,
    ...
    CONSTRAINT stafett_tenant_usage_period_key UNIQUE (tenant_id, period)
);
```

The uniqueness is not weakened by moving it off the primary key — it is the
same btree with the same guarantee. What changes is what the row's *identity*
is made of.

**Single-column natural keys stay legal.** The rule is about tuples, not about
naturalness. `stafett_tenant_billing.tenant_id TEXT PRIMARY KEY`
(`0001_schema.sql:353`) and `stafett_schema_migrations.name TEXT PRIMARY KEY`
(`adapters/persistence/schema.py:31`) are both fine and stay as they are: one
column, one value, nothing to decompose.

Why the tuple loses:

1. **A foreign key to the table stays one column.** A composite key propagates
   into every referencing table as two columns, two index columns, and a
   two-column join predicate — and it propagates transitively, so the third
   table inherits three. Stafett has no FKs to the meter today; the point is
   that adding one must not be a schema migration in two tables.
2. **What makes a row unique changes; what a row *is* does not.** If the meter
   ever gains a currency, or splits by region, the unique constraint gains a
   column and the primary key does not. With a tuple key that same change
   rewrites the key, every index that leads with it, and every reference.
3. **`ON CONFLICT` targets a constraint, not the key.** `record_attempt`
   (`adapters/persistence/billing.py:87`) already writes
   `ON CONFLICT (tenant_id, period)`, which resolves to the named unique
   constraint. That works identically either way, so the tuple buys nothing on
   the write path it would seem to serve.
4. **One place to look.** Every table answers "what is a row here called?" the
   same way, so a reader does not have to check per table whether identity is
   one value or two before writing a query or a log line.

The vendored pgqueuer half is exempt for the same reason as in ADR 0038, though
nothing there conflicts: upstream's tables are all single-column `BIGSERIAL`
keys already.

## Consequences

- **An extra index per table with a natural key.** The surrogate primary key's
  btree plus the unique constraint's btree, where a composite key would need
  one. Two indexes on a table whose row count is bounded by
  tenants × months is not a cost worth optimising; on a table where it would
  be, say so in a comment and revisit this ADR rather than quietly deviating.
- **The surrogate is often read by nothing.** `stafett_tenant_usage.id` appears
  in no query. That is expected and not evidence of a mistake — the column is
  there so the *next* schema change is local. Anyone tempted to drop it should
  read this ADR first, which is the main reason it exists.
- **Identity sequences develop gaps.** Postgres generates the identity value
  before it detects the conflict, so every `ON CONFLICT DO UPDATE` on the meter
  burns a value even though no row is inserted — one per delivery attempt. The
  column is `BIGINT`; at one attempt per nanosecond it lasts ~292 years. Gaps
  in a surrogate key are not a defect, and code must never read the sequence as
  a count.
- **Uniqueness errors name a constraint, not "the primary key".** Adapters
  mapping violations to API errors match on the constraint name
  (`stafett_tenant_usage_period_key`), which is why the constraint is named
  explicitly rather than left to Postgres's autogenerated name. Same reasoning
  as the `CHECK` naming in ADR 0038.
- **Like ADR 0038, this is a review checklist, not a CI check.** A
  `PRIMARY KEY (a, b)` would be caught by a human reading the diff or not at
  all. The schema file is one file and small.

## Alternatives considered

- **Composite primary key on the natural columns.** Rejected on the four points
  above. It is the smaller schema and the worse one to change.
- **Natural single-column key everywhere** (e.g. `tenant_id || '-' || period`
  as `TEXT`). Rejected: a concatenated key is a tuple wearing a disguise, and
  it needs parsing to be read back.
- **Surrogate key with no unique constraint**, uniqueness enforced in the
  service layer. Rejected outright: concurrent workers write this table, and
  losing the constraint lets one tenant accumulate two rows for one month and
  halve its measured usage. The unique constraint is what the upsert conflicts
  against; it is load-bearing, not decorative.
