# Stafett

Stafett is a self-hosted HTTP callback queue for teams that already run
Postgres. Your services call `POST /enqueue` on a container you run; Stafett
commits the job to your database, then delivers it as an HTTP callback with
retries, backoff, and a dead-letter queue, optionally signed with Standard
Webhooks. Delivery is at-least-once.

```text
  your services ──POST /enqueue──► stafett-enqueue ──► your Postgres (schema stafett)
                ◄──── 202 ───────                              │ LISTEN
                                                               ▼
  destination ◄──── POST, retries ─────────────────── stafett-deliver
```

> Status: pre-alpha.

Stafett keeps delivery data and infrastructure under your control. It is not a
broker, workflow engine, hosted relay, or transactional outbox. HTTP is the
current public interface; future compatible interfaces must preserve this
delivery contract.

## Try it

```bash
docker compose -f examples/quickstart/docker-compose.yml up --build
curl -X POST localhost:8000/enqueue -H 'content-type: application/json' \
  -H 'stafett-url: http://receiver:9000/' --data-binary '{"hello": "world"}'
```

## Docs

- [Getting started](docs/getting-started.md)
- [How it works](docs/how-it-works.md)
- [Deployment](docs/deployment.md): Helm, Kubernetes, Compose
- [Configuration](docs/configuration.md)
- [API reference](docs/api-reference.md)
- [Operations](docs/operations.md): inspect, replay, housekeeping
- [Troubleshooting](docs/troubleshooting.md)
- [When not to use Stafett](docs/when-not-to-use.md)

## Repo layout

- `worker/`: the self-hosted images, `stafett-enqueue` and `stafett-deliver` (Python, pgqueuer)
- `deploy/`: the Dockerfile and the Helm chart
- `examples/`: the quickstart Compose stack and a plain Kubernetes manifest
- `portal/`: stafett.dev: site, docs, registration
- `docs/`: public documentation, also served at stafett.dev/docs
- `notes/`: internal direction, release plan, and ADRs
