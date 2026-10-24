# Stafett — Guide for AI Coding Agents

Stafett is a self-hosted webhook delivery worker on the customer's own
Postgres. Apps call `POST /enqueue` on a container the customer runs; it
commits the job before answering `202`. A second deployment of the same
image delivers a signed HTTPS POST with retries, backoff, and a
dead-letter queue.
stafett.dev is the portal: registration, license keys, usage insight.
**Status:** pre-alpha, mid-pivot (ADR 0001).

The code still holds the hosted relay (tenants, API tokens, job dashboard,
billing). E2 makes the enqueue API single-tenant, E4 cuts the rest, and ES
simplifies what is left. Do not extend hosted-only code; read the epic that
owns it first.

## Start here

1. `notes/roadmap.md` — the **Session handoff** block: state, blockers, next
   action. Update it before you finish.
2. `notes/self-host-epics.md` — the epic you are working on.
3. `notes/self-host-model.md` — the model: HTTP API, envelope, worker,
   operator tools, license keys, usage buckets.
4. `notes/decisions/README.md` — ADR index (numbering restarted at 0001).

GitHub Issues is the backlog. Close an issue in the commit that resolves it
(`Closes #N`).

## Commands

Python 3.14, `uv`, `ruff`, `mypy` (strict), pgqueuer 1.6, PostgreSQL 17.
Versions are pinned in `backend/pyproject.toml` / `backend/uv.lock`, never
here. Run from `backend/`:

```bash
uv sync                                       # install deps into .venv
uv run pytest tests/test_delivery.py -q       # scoped; never the whole suite
uv run ruff check . --fix && uv run ruff format .
uv run mypy .
uv run pre-commit install                     # git hook, once per clone
```

Postgres tests (`test_*_pg.py`, `test_pgqueuer_integration.py`) start a
throwaway `postgres:17` testcontainer and need a running Docker daemon.
`docker compose up` from the repo root runs the local stack.

## Layout

- `backend/src/stafett/domain/` — pure core. Never imports FastAPI, Pydantic,
  httpx2, pgqueuer, or adapters; `tests/test_architecture.py` enforces it.
- `backend/src/stafett/adapters/` — `queue/` (pgqueuer worker, envelope),
  `http/` (delivery transport, signing), `persistence/`, `web/` (portal:
  Jinja2 + htmx), `email/`, `api/` (hosted HTTP API, cut in E4).
- `backend/src/stafett/app.py` — composition root.
- `backend/migrations/` — the web interface's (portal's) schema,
  `0001_schema.sql`, applied by `persistence/schema.py`. Pre-alpha: edit in
  place. E4 drops the hosted relay's tables from it (pgqueuer's, jobs, API
  tokens, billing); accounts and logins stay.
  The data plane (customer installs) has no SQL files: `pgq upgrade` with
  `PGQUEUER_SCHEMA=stafett` installs and upgrades it (ADR 0004).
- `backend/tests/dataplane/` — the data plane against a customer-shaped
  database: `pgq upgrade`, coexistence, and pgqueuer's operator tools.
- `docs/`
 is public. `notes/` is internal and never published.

## House rules

**Commit straight to `main`.** No PRs. `git fetch origin` and rebase onto
`origin/main` before committing. Pre-commit (ruff, mypy, pytest) gates every
commit. Recovery from a non-fast-forward push is `--force-with-lease`;
plain `--force` is banned.

**Delivery is at-least-once (ADR 0003).** Copy may say "typically once"
but keeps the term "at-least-once" and never claims exactly-once. Consumers
dedupe on `webhook-id`.

**A dead delivery must raise.** An entrypoint that returns normally tells
pgqueuer the job succeeded. Raising with `on_failure="hold"` parks it in the
DLQ with its request intact for replay.

**A replay must not rewrite history (ADR 0003).** Replay resets the retry
budget; the attempt count comes from the append-only `pgqueuer_log` and only
climbs.

**pgqueuer owns queue state (ADR 0004).** No Stafett column restates status,
attempts, or schedule. Replay, cancel, and inspection are pgqueuer's own
tools (`pgq`, `pgq web`); do not rebuild them.

**The HTTP API is the public contract (ADR 0004).** `202` only after the
commit. Breaking a field or a status code needs a new version. No auth in
the MVP: auth arrives as opt-in config through the one caller dependency,
and every example keeps the port off the public internet.


**The customer's infrastructure is theirs (ADR 0001).** Delivery never waits
on stafett.dev. License or billing state never blocks enqueue or delivery.
Only counts and versions leave the customer's network.

**Never invent crypto.** Signing is Standard Webhooks via the official
library (ADR 0003). License keys are JWT EdDSA with the algorithm pinned
(ADR 0002).

**One database URL.** The worker takes only `DATABASE_URL`, for queries and
LISTEN. pgbouncer transaction mode breaks LISTEN, so behind a pooler the
worker polls on its dequeue timeout; never add a second DSN to fix that.

**stafett.dev gets metrics and key validation, nothing else (ADR 0001).**

**Two roles, no default.** `STAFETT_ROLE` is `api` or `worker`, and every
deployment picks one. Never add an `all` mode.


**Never log payloads, destination URLs, headers, signing keys, license keys,
or login links.** Telemetry carries no customer data (ADR 0008).

**SQL:** triple-quoted everywhere, including one-liners and tests. `TEXT`
not `VARCHAR`, single-column primary keys, the Postgres clock is
authoritative (ADR 0006). All database access is async (asyncpg).

**Portal changes follow ADR 0008.** Read it before touching login, sessions,
CSP, or origins; `tests/test_security_invariants.py` enforces part of it.

**Every delivery path needs a test:** retry, backoff, signature, DLQ, replay.

**Ask before adding surface area.** We build only what we advertise (ADR
0007).

## Style

- Type hints everywhere, mypy strict, `typing.Any` banned; use `object` and
  narrow with `isinstance`.
- `@dataclass(frozen=True, slots=True)` for domain and internal types.
  Pydantic only at HTTP boundaries. Domain ids are NewTypes (ADR 0007).
- JSON is `orjson`, HTTP is one pooled `httpx2.AsyncClient`.
- Custom exception classes for domain errors, carrying the ids.
- Logging: `_log = logging.getLogger(__name__)`, context in `extra={}`.
- No comments or docstrings unless they carry a *why* the code cannot.
