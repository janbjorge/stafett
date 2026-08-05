# Stafett

Hosted HTTP delivery queue. Give us a job and an HTTPS destination — we push
the payload there with retries, Standard Webhooks signing, and a dead-letter
queue.

> Status: pre-alpha.

## Repo layout
- `backend/`  — the HTTP server + delivery engine (Python, pgqueuer)
- `frontend/` — dashboard UI
- `docs/`     — public documentation
- `notes/`    — internal strategy & planning (see notes/README.md)
- `deploy/`   — Dockerfile, Fly.io config (`fly.toml`)
- `examples/` — runnable example apps
