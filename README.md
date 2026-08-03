# Stafett

Hosted HTTP delivery queue. POST a job to Stafett, and we call your URL back
with retries, Standard Webhooks signing, and a dead-letter queue.

> Status: pre-alpha.

## Repo layout
- `backend/`  — the HTTP server + delivery engine (Python, pgqueuer)
- `frontend/` — dashboard UI
- `docs/`     — public documentation
- `notes/`    — internal strategy & planning (see notes/README.md)
- `deploy/`   — Dockerfile, Fly.io config (`fly.toml`)
- `examples/` — runnable example apps
