# Stafett

Stafett is a self-hosted HTTP callback queue for teams that already run
Postgres. Your services call `POST /enqueue` on a container you run; Stafett
commits the job to your database, then delivers it as an HTTP callback with
retries, backoff, and a dead-letter queue, optionally signed with Standard
Webhooks. Delivery is at-least-once.

> Status: pre-alpha.

Stafett keeps delivery data and infrastructure under your control. It is not a
broker, workflow engine, hosted relay, or transactional outbox. HTTP is the
current public interface; future compatible interfaces must preserve this
delivery contract.

## How it works

Nothing leaves your network except the deliveries themselves. Stafett never
calls stafett.dev.

### The pieces

Stafett is one container image whose command picks the role. You deploy each
role separately, and both point at the same Postgres database.

```text
 YOUR NETWORK (e.g. one Kubernetes namespace)
 ┌────────────────────────────────────────────────────────────────┐
 │                                                                │
 │  your services                                                 │
 │      │ POST /enqueue                                           │
 │      ▼                                                         │
 │  ┌──────────────┐   commit job    ┌───────────────────────┐    │
 │  │ stafett-     │────────────────►│ your Postgres         │    │
 │  │ enqueue      │                 │ schema "stafett"      │    │
 │  └──────────────┘                 │   pgqueuer            │    │
 │                                   │   pgqueuer_log        │    │
 │                                   └───────┬───────────▲───┘    │
 │                           NOTIFY, dequeue │           │ result │
 │                                           ▼           │        │
 │                                   ┌───────────────────┴───┐    │
 │                                   │ deliver               │    │
 │                                   │                       │    │
 │                                   └───────────┬───────────┘    │
 └───────────────────────────────────────────────┼────────────────┘
                                                 │ POST, signed if
                                                 │ deliver has a secret
                                                 ▼
              destination (internal service or third party)
```

- **`enqueue`** serves `POST /enqueue` and `/healthz`. It answers `202` only
  after the job is committed. It never holds the signing secret.
- **`deliver`** picks jobs up from Postgres, POSTs them (signed, if it
  has a signing secret), and records the result. It serves no HTTP.
- **Postgres** is yours. Stafett keeps everything in one schema, `stafett`,
  using [pgqueuer](https://github.com/janbjorge/pgqueuer) as the queue
  engine. There is no other datastore, broker, or cache.

They are two roles, deployed separately, because they scale on different
signals. Enqueue scales with your request rate; delivery scales with backlog
and how fast destinations answer. A `deliver` pod that crashes never takes
`POST /enqueue` down with it.

## Try it

```bash
docker compose -f examples/quickstart/docker-compose.yml up --build
curl -X POST localhost:8000/enqueue -H 'content-type: application/json' \
  -H 'stafett-url: http://receiver:9000/' --data-binary '{"hello": "world"}'
```

## Docs

- [Getting started](docs/getting-started.md)
- [Deployment](docs/deployment.md): Helm, Kubernetes, Compose
- [Reference](docs/reference.md): configuration and HTTP API
- [Operations](docs/operations.md): inspect, replay, housekeeping
- [Troubleshooting](docs/troubleshooting.md)
- [When not to use Stafett](docs/when-not-to-use.md)

## Repo layout

- `worker/`: the self-hosted image, `ghcr.io/janbjorge/stafett`; its command picks the role (Python, pgqueuer)
- `deploy/`: the Dockerfile and the Helm chart
- `examples/`: the quickstart Compose stack
- `docs/`: public documentation
- `notes/`: internal direction, release plan, and ADRs
