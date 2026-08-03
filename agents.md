# AGENTS.md

Stafett — HTTP job queue on Postgres. Clients `POST /enqueue`; we deliver each job
to their HTTPS callback with retries, backoff, HMAC signing, and a dead-letter queue.

**Status:** pre-alpha.

## Start here
Read `notes/roadmap.md` first — the **Session handoff** block at the top holds the
current state, the open blocker, and the next action. Decisions live in
`notes/decisions/` as numbered ADRs. Update the handoff block before you finish.

## Stack
Python 3.14 · uv (deps/venv) · FastAPI · pgqueuer (queue engine) · PostgreSQL · Docker

## Performance (keep a light eye)
- Delivery is IO-bound (HTTP callbacks). A single asyncio process on uvloop
  saturates a DB connection before needing more processes — don't add process
  fan-out speculatively.
- Reuse one `httpx2.AsyncClient` (pooled) for delivery; never one client per job.
- Never block the event loop (no sync DB/HTTP/`time.sleep` in async paths).
- 3.14 free-threaded build is an option only if a CPU-bound hotspot appears;
  HMAC/signing is cheap, so default (GIL) build is fine. Measure before switching.

## Layout
- `backend/src/stafett/domain/` — pure core: frozen dataclasses, services, ports.
  Never import FastAPI, Pydantic, httpx2, pgqueuer, or adapters here.
- `backend/src/stafett/adapters/api/` — FastAPI + Pydantic input adapter. Keep thin.
- `backend/src/stafett/adapters/queue/` — queue-engine output adapters and worker inputs.
- `backend/src/stafett/adapters/http/` — callback transport output adapters.
- `backend/src/stafett/adapters/persistence/` — Stafett-owned queries, once tables exist.
- `backend/src/stafett/app.py` — composition root; wires adapters to domain ports.
- `frontend/` — dashboard
- `docs/` — public · `notes/` — internal planning, tracked in git but never
 published to the docs site or linked from the README

## Commands
```bash
docker compose up             # local stack
uv sync                       # install deps into .venv
uv run pytest                 # tests
uv run ruff check . && uv run mypy .   # lint + types

# run processes (no custom CLI — use the tools we already depend on)
gunicorn stafett.app:app -k uvicorn.workers.UvicornWorker -b 0.0.0.0:8000
pgq run …                     # delivery worker (pgqueuer CLI)
```

## Rules
- **Never invent crypto.** HMAC signing follows the Standard Webhooks spec.
- **Delivery is at-least-once.** Consumers must be idempotent — say so in every doc.
- **LISTEN/NOTIFY needs a direct, non-pooled connection.** pgbouncer transaction
  pooling breaks listeners. Never route the listener through the pool.
- **Scope is frozen.** No DAGs/workflows, inbound webhook gateway, or broad
  enterprise surface. Free-tier tenancy is limited to ADR 0004; paid customers
  get dedicated Stafett + Postgres. Ask before adding surface area.
- Follow ADR 0006/0007: endpoints call input services, domain uses output ports,
  Pydantic stays at the API boundary, and query classes accept connections.
- **Infra:** local Docker Compose; reference deploy on Fly.io (`deploy/fly.toml`).
  Listener DSN must stay direct / non-pooled on Fly Postgres too.
- Keep the enqueue and status endpoints compatible with the MCP async task
  lifecycle (call-now, fetch-later). Don't break that shape.
- Never log payloads, callback URLs with secrets, or signing keys.
- **JSON encode/decode is `orjson`.** No stdlib `json.loads` / `json.dumps` for
  Stafett-owned job JSON (ADR 0015).

## Style
- Type hints everywhere, mypy strict. Pydantic models for all request/response bodies.
- Every delivery path needs a test: retry, backoff, signature verification, DLQ, replay.
