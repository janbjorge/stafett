# 0043: Postgres's Clock Is Authoritative for Storage and Comparisons

**Status:** accepted (2026-08-09)

## Context

Every Stafett column that holds an instant is `TIMESTAMPTZ` (ADR 0038), but
nothing has said *which clock* fills or compares against those columns. In
practice the codebase reads two different clocks:

- Postgres's own clock (`now()`, `clock_timestamp()`), only inside SQL text.
- The app server's clock, via `stafett.domain.jobs.models.utcnow()` (a thin
  wrapper over `datetime.now(UTC)`), called from domain services and bound
  into query parameters or written straight into a row.

`utcnow()` exists because the domain layer cannot import asyncpg or call
Postgres (AGENTS.md's hexagonal rule, ADR 0007): a pure function was the only
clock a domain service could reach. That constraint quietly became "the app
clock decides what counts as *now* for the database," which is wrong whenever
more than one app process exists — a worker, an API instance, and an operator
process each carry a slightly different clock, and none of them is
Postgres's. A rate-limit window, a login-link expiry, or the "delivered in
the last 24h" metric can all disagree with the row they are being compared
against by however far that process's clock has drifted.

## Decision

Postgres's clock is authoritative for anything that is stored in, or
compared against, a Postgres-owned column. Concretely:

1. **A comparison against a Postgres-owned column happens in SQL, using
   Postgres's clock**, never a Python-computed instant bound as a parameter.
   `WHERE updated_at >= now() - interval '24 hours'` is correct;
   `WHERE updated_at >= $2` with `$2 = utcnow() - ROLLING_WINDOW` is not. Pass
   the interval, not the instant, when a query needs a window.
2. **A timestamp written to a Postgres-owned row is assigned by Postgres**
   (`DEFAULT now()`, or `now()` in the `INSERT`/`UPDATE` text), not passed in
   from `utcnow()`. The row's instant then always matches the clock that will
   later be used to query it.
3. **`utcnow()` stays legitimate where nothing Postgres-owned is involved**:
   arithmetic entirely inside a signed cookie (idle/absolute session expiry),
   the Standard Webhooks wire timestamp (ADR 0016 — the receiver validates it
   against its own clock and tolerance, not ours), and the in-memory queue
   backend (ADR 0005 — tests and demos, no Postgres underneath). These don't
   move.
4. Where a domain service needs "a window ago" for a Postgres-backed port
   (rate limiting, rolling metrics, expiry sweeps), the port takes a
   `timedelta`, and the Postgres-backed implementation turns it into `now() -
   $interval` in SQL. The domain never manufactures the instant itself.

## Consequences

This is a real gap, not a paper rule — auditing the codebase against it
(2026-08-09) found the app clock crossing into Postgres-owned territory in
several places. None of these are fixed yet; they're recorded here as the
punch list this ADR creates.

**Needs a fix — app clock bound into a Postgres query or write:**

- `backend/src/stafett/adapters/persistence/read_models.py:77,173,251` —
  `utcnow() - ROLLING_WINDOW` computed in Python and bound as `$2` against
  `updated_at` / `created`.
- `backend/src/stafett/adapters/queue/pgqueuer_backend.py:38` — `delay =
  job.execute_after - utcnow()` decides the engine's `execute_after` from the
  app clock.
- `backend/src/stafett/domain/jobs/service.py:49` — `execute_after =
  utcnow() + timedelta(seconds=...)`, persisted via the engine.
- `backend/src/stafett/domain/schedules/service.py:48,77` — `next_run_at`
  computed from `utcnow()`, then persisted and later compared.
- `backend/src/stafett/domain/accounts.py:143,155,163,182,197` — login-token
  `created_at`/`expires_at`, the `delete_expired` cutoff, the
  `invalidate_sessions` cutoff, and the `redeem` expiry check.
- `backend/src/stafett/domain/auth.py:95,118,125` — attempt `created_at`,
  `touch`, and `revoke` timestamps.
- `backend/src/stafett/domain/ratelimit.py:98,108,112` — attempt-window
  `since` and the `delete_before` sweep cutoff.
- `backend/src/stafett/domain/jobs/limits.py:47` — enqueue rate-limit window
  `since`.
- `backend/src/stafett/domain/billing.py:67` — billing period `moment`.

**Exempt — no Postgres column involved:**

- `backend/src/stafett/adapters/web/session_guard.py:54`,
  `backend/src/stafett/adapters/web/security.py:293` — idle/absolute session
  expiry is pure arithmetic on a signed cookie's own claims.
- `backend/src/stafett/adapters/web/templating.py:135,144` — "time ago" /
  "in X" display strings, relative to render time; cosmetic, not a
  correctness decision.
- `backend/src/stafett/adapters/http/signing.py:30` — Standard Webhooks
  wire timestamp; the spec has the *receiver* validate it, not us.
- `backend/src/stafett/adapters/queue/memory.py`,
  `backend/src/stafett/adapters/queue/memory_reads.py` — in-memory backend,
  tests and demos only (ADR 0005).

**Borderline, lower severity** — `accounts.py`'s `sign_out_everywhere` cutoff
and the `issued_at` it's later compared against are both app-clock in origin,
so the comparison is internally consistent even though neither side is
Postgres's clock. Worth tightening when the affected ports change for the
items above, not urgent on its own.

- Fixing the "needs a fix" list means changing several port signatures
  (`AttemptHistoryPort`, `TenantUsagePort`, `AccountRepository`,
  `LoginTokenRepository`, and friends) from "domain hands over an instant" to
  "domain hands over an interval, adapter asks Postgres for *now*." That's a
  multi-file change, tracked separately rather than folded into this ADR.
- `stafett.domain.jobs.models.utcnow()` remains the one call site for a
  same-process clock reading; the rule is about what it's allowed to touch,
  not about removing it.
