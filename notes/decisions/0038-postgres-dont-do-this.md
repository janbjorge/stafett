# 0038: The Postgres wiki's "Don't Do This" list is a schema rule

**Status:** accepted (2026-08-09)

## Context

Stafett is one Postgres database (ADR 0033) with one schema file
(`backend/migrations/0001_schema.sql`) that is edited in place while pre-alpha.
Every type choice in it is cheap to change today and expensive to change once a
tenant has rows in it. The `text`-everywhere, `timestamptz`-everywhere shape the
schema already has was arrived at by habit rather than by a written rule, so
nothing stops the next table from arriving with a `varchar(255)`, a
`timestamp without time zone`, or a `NOT IN (SELECT ...)` in a read model.

The PostgreSQL wiki maintains the canonical list of these mistakes:
<https://wiki.postgresql.org/wiki/Don't_Do_This>. It is short, it is specific,
and every entry has a stated alternative. Adopting it wholesale is cheaper than
re-arguing each item per table.

## Decision

The wiki page is normative for Stafett-owned SQL. New tables, columns, views,
and queries follow it; a deviation needs a comment in the schema saying why.

The items, and where the current schema stands on each:

**Types**

1. **`text`, never `char(n)` or `varchar(n)`.** `char(n)` pads to width and
   `varchar(n)` buys nothing over `text` while turning a length change into a
   migration. Where a length actually matters, it is a `CHECK`:
   `stafett_api_tokens.name` is `TEXT NOT NULL CHECK (char_length(name) BETWEEN
   1 AND 80)` (`0001_schema.sql:295`).
2. **`timestamptz`, never `timestamp`.** A bare `timestamp` stores a picture of
   a clock, not an instant, and Stafett's whole job is scheduling instants.
   Every Stafett column is `TIMESTAMPTZ`; there is no `timestamp` in the
   Stafett-owned half. This holds even for values we know are UTC — the column
   type is the only place that knowledge can live where a reader will find it.
3. **No `timestamp(0)` / `timestamptz(0)`.** A precision modifier *rounds*, so a
   value can land in the future. Truncate at write time with
   `date_trunc('second', ...)` if a second's resolution is wanted.
4. **No `timetz`, and therefore no `CURRENT_TIME`** (which returns `timetz`).
   Use `now()` / `CURRENT_TIMESTAMP`.
5. **No `money`.** No fractional cents, no currency, locale-dependent output.
   Billing amounts (ADR 0017) are `numeric` with the currency in its own
   column, or integer minor units — decided when billing is built, but not
   `money`.
6. **Identity columns, not `serial`.** Stafett's own tables sidestep this
   entirely: every primary key is a client-generated `UUID`, because the public
   job id is minted by the domain before the row exists (ADR 0008).

**SQL**

7. **`NOT EXISTS`, never `NOT IN (SELECT ...)`.** One NULL in the subquery makes
   the whole predicate return nothing, and the planner cannot turn it into an
   anti-join. There is currently no `NOT IN` in the codebase.
8. **Half-open ranges, not `BETWEEN`, for anything time-like.** `BETWEEN` is
   inclusive on both ends, so an hourly bucket double-counts a row landing
   exactly on the boundary. The statistics query already reads
   `l.created >= $2 AND l.created < $4` (`read_models.py:187`). `BETWEEN` stays
   allowed in the two integer `CHECK` constraints where both endpoints are
   genuinely wanted (`char_length(...) BETWEEN 1 AND 80`, `priority BETWEEN
   -100 AND 100`).
9. **Lower-case, underscore-separated identifiers, never quoted.** Postgres
   folds unquoted names down; a mixed-case name means every reference forever
   after needs quotes. Already true throughout.
10. **No rules, no table inheritance.** Rules rewrite queries in ways nobody
    predicts; inheritance is not the partitioning feature and not an
    object model. Stafett uses triggers (`stafett_jobs_notify`,
    `stafett_jobs_touch_updated_at`) and a view (`stafett_job_state`). If job
    history ever needs partitioning, it is declarative partitioning.

**Deployment**

11. **UTF-8 databases, never `SQL_ASCII`.** `SQL_ASCII` is not an encoding, it
    is the absence of one, and it cannot be undone after the fact. Nothing sets
    `--encoding`; the `postgres:17` image defaults to UTF-8, in
    `docker-compose.yml` and in the test container
    (`backend/tests/conftest.py:25`).
12. **No `trust` auth over TCP/IP.** Not even locally, so that the local stack
    matches production in the one way that matters. `docker-compose.yml` sets
    `POSTGRES_PASSWORD` and leaves `POSTGRES_HOST_AUTH_METHOD` unset, which
    leaves the image on `scram-sha-256`.
13. **`psql -W` / `--password` is noise.** psql prompts on its own when the
    server asks. Not worth a rule, listed for completeness.

**The vendored pgqueuer half is exempt.** Everything between the `BEGIN
generated` / `END generated` markers is `pgq sql install` output, reproduced
verbatim so that regenerating it is a copy-paste (ADR 0036). It uses `BIGSERIAL`
in three tables and a column named `count`. Both are upstream's call. Do not
"fix" them in the file — that breaks the regenerate step for no gain. A change
here belongs upstream.

## Consequences

- The list is a review checklist, not a check in CI. Nothing enforces it
  mechanically; a `varchar(255)` would be caught by a human reading the diff or
  not at all. A `sqlfluff` or grep-based guard on the Stafett-owned half of the
  schema file is possible later, and cheap, but the file is small enough that
  the rule has been carrying itself so far.
- Adopting this today costs nothing: the schema was already compliant on all 13
  items when they were checked against it. This ADR is about the *next* table,
  and about not having to relitigate `text` versus `varchar(n)` in review.
- **Length limits move out of the type system.** `text` plus a `CHECK` means the
  limit is a constraint name in an error message rather than a type, so
  adapters have to map constraint violations to useful API errors themselves —
  which they already do for `stafett_jobs_last_latency_check`.
- The exemption creates a visible inconsistency: one database, two conventions,
  `BIGSERIAL` above the marker and `UUID` below it. That is the price of
  vendoring, and the marker comment is what makes it legible.
- Two entries are bets on the future rather than descriptions of the present:
  `money` (nothing is billed yet) and declarative partitioning (nothing is
  partitioned yet). Revisit them when the code exists; ADR 0017's billing work
  is the likely trigger for the first.
