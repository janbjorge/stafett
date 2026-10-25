# Stafett

Hosted HTTP delivery queue. Give us a job and an HTTPS destination — we push
the payload there with retries, Standard Webhooks signing, and a dead-letter
queue.

> Status: pre-alpha.

## Repo layout
- `worker/`   — the self-hosted image: HTTP API and delivery (Python, pgqueuer)
- `portal/`   — stafett.dev: site, login, license keys, usage
- `docs/`     — public documentation
- `notes/`    — internal strategy & planning (see notes/README.md)
- `deploy/`   — Dockerfile
