# 0006: Postgres hygiene: the wiki list, single-column keys, Postgres's clock

**Status:** accepted (2026-10-24)

**Superseded 2026-12-03 (D6-N):** Stafett owns no tables and runs one query of its own, so these rules have nothing to govern. Read them here if Stafett ever owns tables again.

**Replaces (old numbering):** ADR 0038 (the "Don't Do This" list is a schema rule), ADR 0040
(no composite primary keys), ADR 0043 (Postgres's clock is authoritative).
Read them at `a576927`.

## Context

Stafett now ships SQL into the customer's Postgres: the `stafett` schema with
pgqueuer's tables, our functions, views, roles, and `stafett.usage`. The
portal has its own database for customers, keys, and usage buckets. Both are
cheap to change before the first install and expensive after, because the
customer's schema can no longer be wiped. Migrations append from here on.

The three old ADRs held up unchanged in substance. Their examples named
hosted tables (`stafett_jobs`, `stafett_api_tokens`, `stafett_tenant_usage`)
and a punch list of file anchors that the pivot deletes. This ADR keeps the
rules and drops the examples.

## Decision

1. **The PostgreSQL wiki's "Don't Do This" page is normative** for
   Stafett-owned SQL: <https://wiki.postgresql.org/wiki/Don't_Do_This>. A
   deviation needs a comment in the migration saying why. The items that bite
   most often:
   - `TEXT`, never `char(n)` or `varchar(n)`. A length limit is a named
     `CHECK`.
   - Enum-like values are `TEXT` with a named `CHECK`, not a Postgres enum.
   - `timestamptz`, never `timestamp`, and no precision modifier.
   - No `money`. Amounts are integer minor units or `numeric` with the
     currency in its own column.
   - Identity columns, never `serial`.
   - `NOT EXISTS`, never `NOT IN (SELECT ...)`.
   - Half-open ranges (`>= a AND < b`) for anything time-like, never
     `BETWEEN`.
   - Lower-case unquoted identifiers. No rules, no table inheritance.
2. **pgqueuer's schema is exempt.** `pgq upgrade` creates it (ADR 0004).
   Its `BIGSERIAL` keys and its `count` column are upstream's call. A fix
   belongs upstream.

3. **A primary key is one column, never a tuple.** It is either a
   domain-minted identifier, a `BIGINT GENERATED ALWAYS AS IDENTITY`, or a
   single natural column. Whatever combination makes a row unique becomes a
   named `UNIQUE` constraint. Example: `stafett_usage_buckets` has an identity
   `id` and `UNIQUE (license_id, bucket_start)`. `stafett.usage` keys on
   `bucket_start` alone, which is one column and fine.
4. **Constraints are named explicitly.** Adapters map a violation to an error
   by constraint name, so the name is part of the contract.
5. **Postgres's clock is authoritative** for anything stored in, or compared
   against, a Postgres-owned column:
   - A comparison happens in SQL with `now()`. Pass the interval, not the
     instant: `WHERE updated_at >= now() - $1::interval`.
   - A timestamp written to a row comes from `DEFAULT now()` or `now()` in the
     statement text, not from the application clock.
   - A port that needs "a window ago" takes a `timedelta`. The Postgres
     adapter turns it into `now() - $interval`. The domain never builds the
     instant itself.
   - `POST /enqueue` follows the same rule: the caller passes
     `queue.delay_seconds`, and Postgres computes `execute_after`.

6. **The application clock stays legitimate where no Postgres column is
   involved:** expiry arithmetic inside a signed cookie, the Standard Webhooks
   wire timestamp (the receiver checks it against its own clock), and the
   "time ago" text in a rendered page.

## Consequences

- The list is a review checklist, not a CI check. A `varchar(255)` or a
  `PRIMARY KEY (a, b)` is caught by a reader of the diff or not at all.
- Tables with a natural key carry two btrees, the surrogate key and the
  unique constraint. That cost is accepted; it keeps the next schema change
  local.
- Identity sequences have gaps, because `ON CONFLICT DO UPDATE` burns a value
  per upsert. Code never reads a sequence as a count.
- The customer's database settings are not ours. Encoding, auth method, and
  version are documented requirements, not rules we enforce. The wiki's
  deployment items (UTF-8, no `trust` over TCP) still apply to our portal
  database and to the local compose stack.
- One known deviation from rule 5: the worker computes the usage
  `bucket_start` from the attempt's finish time on its own clock, because the
  counter is aggregated in process before the flush. A few seconds of skew
  can move an attempt into the neighbouring 5-minute bucket. Totals are
  unaffected.

**Amended 2026-12-03 (D6-C):** The `Stafett-Delay-Seconds` header is removed,
so `POST /enqueue` no longer passes a delay and sets no `execute_after`. The
queue default applies.
