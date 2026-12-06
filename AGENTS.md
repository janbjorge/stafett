# Stafett — Guide for AI Coding Agents

Stafett is a self-hosted webhook delivery worker on the customer's own
Postgres. Apps call `POST /enqueue` on a container the customer runs; it
commits the job before answering `202`. A second deployment of the same
image delivers a signed HTTPS POST with retries, backoff, and a dead-letter
queue.
**Status:** pre-alpha. `docs/` describes the self-hosted worker. The portal
was deleted on 2026-12-03; read it at `0df3aad`. stafett.dev is built from
`site/` by `site/build.py` and deployed by `.github/workflows/pages.yml`.

## Start here

1. `notes/roadmap.md`, **Session handoff**: state, blockers, next action.
   Update it before you finish.
2. `notes/product-direction.md`: product goal, boundary, and validation gate.
3. `notes/release-plan.md`: publishing decisions and release work.
4. `notes/decisions/README.md`: the ADR index.

GitHub Issues is the backlog; close one with `Closes #N` in its commit.

## Layout and commands

- `worker/`: the self-hosted image, one flat package `stafett_worker`.
  One image, built by `deploy/Dockerfile`; its command picks the role:
  `enqueue` serves the HTTP API, `deliver` delivers, `setup` installs the
  `stafett` schema with pgqueuer's own upgrade (ADR 0004).
- `docs/` is the user documentation, rendered on stafett.dev. `notes/` is
  the maintainers' working notes: in the repository, never on the site.

Python 3.14, `uv`, mypy strict, PostgreSQL 17. Versions live in
`worker/pyproject.toml` and `worker/uv.lock`. From `worker/`:

```bash
uv sync
uv run pytest tests/test_delivery.py -q   # scoped; never the whole suite
uv run ruff check . --fix && uv run ruff format . && uv run mypy .
```

`test_*_pg.py` start a `postgres:17` testcontainer and need Docker.
`uv tool install pre-commit && pre-commit install` (once per clone) mirrors CI.

## Invariants

- **Commit straight to `main`** after `git fetch` and a rebase onto
  `origin/main`. Pre-commit gates every commit. `--force-with-lease` only.
- **At-least-once (ADR 0003).** Copy may say "typically once", never
  exactly-once. Consumers dedupe on `webhook-id`.
- **A dead delivery raises** with `on_failure="hold"`, so pgqueuer parks it
  in the DLQ for replay. Returning normally means success.
- **pgqueuer owns queue state (ADR 0004).** No Stafett job table or column.
  Inspect, replay, and cancel are pgqueuer's dashboard (below), not `pgq`.
  Replay resets the retry budget; attempts shown come from `pgqueuer_log`
  and only climb.
- **The HTTP API is the contract (ADR 0004).** `202` only after the commit.
  The enqueue app also serves pgqueuer's dashboard at `/dashboard` and
  Prometheus metrics at `/metrics`; the docs teach these, not `pgq`. No auth
  on any of it in the MVP; keep the port off the public internet.
- **The customer's infrastructure is theirs (ADR 0001).** The worker never
 calls stafett.dev. License keys and usage reporting are deferred; if they
 return, they never block enqueue or delivery.
- **Never invent crypto.** Webhook signing is Standard Webhooks via the
  official library (ADR 0003).
- **One direct `DATABASE_URL`.** Poolers break LISTEN and are out of scope;
  never add a second DSN. **The role is the command** (`enqueue`, `deliver`,
  `setup`), never an env var, and never an `all` mode.
- **Never log** payloads, destination URLs, headers, or signing secrets.
- **SQL** is triple-quoted; all database access is asyncpg.
- **Every delivery path has a test:** retry, backoff, signature, DLQ, replay.
- **Ask before adding surface area** (ADR 0007).

## Style

- Type hints everywhere, mypy strict, no `typing.Any`: use `object` and
  narrow with `isinstance`.
- `@dataclass(frozen=True, slots=True)` inside; Pydantic only at HTTP
  boundaries. Ids are `NewType`s. The delivery policy (`policy.py`) imports
  no I/O library.
- JSON goes through pydantic (`model_dump_json`, `pydantic_core.from_json`); HTTP is one pooled `httpx2.AsyncClient`.
- Custom exceptions carry their ids. `_log = logging.getLogger(__name__)`,
  context in `extra={}`.
- Comments and docstrings only for a *why* the code cannot carry.
