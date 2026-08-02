# AGENTS.md

Stafett — HTTP job queue on Postgres. Clients `POST /enqueue`; we deliver each job
to their HTTPS callback with retries, backoff, HMAC signing, and a dead-letter queue.

**Status:** pre-alpha.

## Stack
Python 3.14 · uv (deps/venv) · FastAPI · pgqueuer (queue engine) · PostgreSQL · Docker

## Performance (keep a light eye)
- Delivery is IO-bound (HTTP callbacks). A single asyncio process on uvloop
  saturates a DB connection before needing more processes — don't add process
  fan-out speculatively.
- Reuse one `httpx.AsyncClient` (pooled) for delivery; never one client per job.
- Never block the event loop (no sync DB/HTTP/`time.sleep` in async paths).
- 3.14 free-threaded build is an option only if a CPU-bound hotspot appears;
  HMAC/signing is cheap, so default (GIL) build is fine. Measure before switching.

## Layout
- `backend/src/stafett/api/` — HTTP endpoints. Keep thin.
- `backend/src/stafett/delivery/` — push worker, retry, signing, DLQ. **This is the product.**
- `backend/src/stafett/db/` — schema and queries
- `frontend/` — dashboard
- `docs/` — public · `notes/` — internal, gitignored, never publish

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
- **Scope is frozen.** No DAGs/workflows, no multi-tenancy, no inbound webhook
  gateway, no hosted cloud. Ask before adding surface area.
- **Infra:** local Docker Compose; reference deploy on Fly.io (`deploy/fly.toml`).
  Listener DSN must stay direct / non-pooled on Fly Postgres too.
- Keep the enqueue and status endpoints compatible with the MCP async task
  lifecycle (call-now, fetch-later). Don't break that shape.
- Never log payloads, callback URLs with secrets, or signing keys.

## Style
- Type hints everywhere, mypy strict. Pydantic models for all request/response bodies.
- Every delivery path needs a test: retry, backoff, signature verification, DLQ, replay.
