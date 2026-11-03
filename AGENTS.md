# Stafett — Guide for AI Coding Agents

Stafett is a self-hosted webhook delivery worker on the customer's own
Postgres. Apps call `POST /enqueue` on a container the customer runs; it
commits the job before answering `202`. A second deployment of the same
image delivers a signed HTTPS POST with retries, backoff, and a dead-letter
queue. stafett.dev is the portal: the site, docs, and registration.
**Status:** pre-alpha. `docs/` and the landing page describe the self-hosted
worker.

## Start here

1. `notes/roadmap.md`, **Session handoff**: state, blockers, next action.
   Update it before you finish.
2. `notes/product-direction.md`: product goal, boundary, and validation gate.
3. `notes/release-plan.md`: publishing decisions and release work.
4. `notes/decisions/README.md`: the ADR index.

GitHub Issues is the backlog; close one with `Closes #N` in its commit.

## Layout and commands

- `worker/`: the self-hosted image, one flat package `stafett_worker`.
  Two images, one per role (`deploy/Dockerfile` targets): `stafett-enqueue`
  serves the HTTP API, `stafett-deliver` delivers. `<image> setup` installs
  the `stafett` schema with pgqueuer's own upgrade (ADR 0004).
- `portal/`: stafett.dev, package `stafett`. `domain/` is pure (enforced by
  `tests/test_architecture.py`); `adapters/` holds persistence, web (Jinja2 +
  htmx), email, and api; `app.py` is the composition root;
  `migrations/0001_schema.sql` is edited in place until there are users.
- `docs/` is public. `notes/` is internal and never published.

Python 3.14, `uv`, mypy strict, PostgreSQL 17. Versions live in each
package's `pyproject.toml` and `uv.lock`. From `worker/` or `portal/`:

```bash
uv sync
uv run pytest tests/test_delivery.py -q   # scoped; never the whole suite
uv run ruff check . --fix && uv run ruff format . && uv run mypy .
```

`test_*_pg.py` start a `postgres:17` testcontainer and need Docker.
`uv run pre-commit install` (once per clone) mirrors CI.

## Invariants

- **Commit straight to `main`** after `git fetch` and a rebase onto
  `origin/main`. Pre-commit gates every commit. `--force-with-lease` only.
- **At-least-once (ADR 0003).** Copy may say "typically once", never
  exactly-once. Consumers dedupe on `webhook-id`.
- **A dead delivery raises** with `on_failure="hold"`, so pgqueuer parks it
  in the DLQ for replay. Returning normally means success.
- **pgqueuer owns queue state (ADR 0004).** No Stafett job table or column.
  Replay, cancel, and inspection are `pgq` tools. Replay resets the retry
  budget; attempts shown come from `pgqueuer_log` and only climb.
- **The HTTP API is the contract (ADR 0004).** `202` only after the commit.
  No auth in the MVP; keep the port off the public internet.
- **The customer's infrastructure is theirs (ADR 0001).** The worker never
 calls stafett.dev. License keys and usage reporting are deferred; if they
 return, they never block enqueue or delivery.
- **Never invent crypto.** Webhook signing is Standard Webhooks via the
  official library (ADR 0003).
- **One direct `DATABASE_URL`.** Poolers break LISTEN and are out of scope;
  never add a second DSN. **Two roles, two images:** the role is the image's
  command, never an env var, and never an `all` mode.
- **Never log** payloads, destination URLs, headers, signing secrets,
  or login links (ADR 0008).
- **SQL** is triple-quoted everywhere; `TEXT`, single-column keys, named
  constraints, Postgres's clock (ADR 0006). All database access is asyncpg.
- **Portal security follows ADR 0008**; read it before touching login,
  sessions, CSP, or origins.
- **Every delivery path has a test:** retry, backoff, signature, DLQ, replay.
- **Ask before adding surface area** (ADR 0007).

## Style

- Type hints everywhere, mypy strict, no `typing.Any`: use `object` and
  narrow with `isinstance`.
- `@dataclass(frozen=True, slots=True)` inside; Pydantic only at HTTP
  boundaries. Ids are `NewType`s. The delivery policy (`policy.py`) imports
  no I/O library.
- JSON is `orjson`; HTTP is one pooled `httpx2.AsyncClient`.
- Custom exceptions carry their ids. `_log = logging.getLogger(__name__)`,
  context in `extra={}`.
- Comments and docstrings only for a *why* the code cannot carry.
