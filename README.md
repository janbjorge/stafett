# Stafett

HTTP job queue on Postgres. POST a job, we call your URL back — reliably,
with retries, on the Postgres you already run. No Redis, no vendor lock-in.

> Status: pre-alpha. Nothing works yet.

## Repo layout
- `backend/`  — the HTTP server + delivery engine (Python, pgqueuer)
- `frontend/` — dashboard UI
- `docs/`     — public documentation
- `notes/`    — internal strategy & planning (see notes/README.md)
- `deploy/`   — Dockerfile, Fly.io config (`fly.toml`)
- `examples/` — runnable example apps
