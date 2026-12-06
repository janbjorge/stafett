# Changelog

## Unreleased

- The default `STAFETT_MAX_DELIVERY_ATTEMPTS` is 20, up from 5. A failing job now retries for about 58 minutes instead of about 15 seconds before it is dead, so a receiver's deploy or a short outage no longer fills the dead-letter queue. Set it to 5 to keep the old behaviour. The quickstart keeps 5 so its failure demo stays short.

## 0.4.0 (2026-12-06)

- The chart is now `oci://ghcr.io/janbjorge/charts/stafett`, renamed from `stafett-worker`. `helm install stafett` creates `stafett-enqueue` and `stafett-deliver`. The chart gains `nameOverride` and `fullnameOverride`.
- Breaking: `database.existingSecret` and `database.key`, and `signing.existingSecret` and `signing.key`, replace `secret.existingSecret`. The chart can read a Secret you already have, such as CloudNativePG's `<cluster>-app` (key `uri`). The signing Secret defaults to the database Secret.
- New chart values: `podAnnotations`, `podLabels`, `affinity`, `topologySpreadConstraints`, `priorityClassName`, and `image.digest`.
- `metrics.serviceMonitor.enabled` creates a Prometheus Operator ServiceMonitor for `/metrics`. Each role with more than one replica gets a PodDisruptionBudget.
- `networkPolicy.enabled` lets only `networkPolicy.from` reach `enqueue`, and nothing reach `deliver`. `helm test` calls the `enqueue` Service's `/healthz`.
- The quickstart is one file: `curl -fsSLO https://stafett.dev/quickstart/compose.yaml`, then `docker compose up --wait`. No checkout needed.
- `deploy/compose/compose.yaml` runs Stafett on one host against your own Postgres: see "Docker Compose" in `docs/deployment.md`.
- No change to the worker.

## 0.3.0 (2026-12-04)

- `enqueue` serves pgqueuer's dashboard at `/dashboard/`: inspect jobs, see why a job failed, replay dead jobs, and cancel queued ones. It has no auth, so keep port 8000 internal.
- `enqueue` serves Prometheus metrics at `/metrics`.
- `setup` also applies pgqueuer's autovacuum settings to the queue tables.
- The docs use the dashboard instead of the `pgq` CLI, and no longer show how to enqueue with pgqueuer inside a transaction.

## 0.2.0 (2026-12-04)

- The chart's README and the docs install and upgrade from `oci://ghcr.io/janbjorge/charts/stafett-worker`. The 0.1.0 chart's README still said the image was not published.
- The quickstart pulls `ghcr.io/janbjorge/stafett` instead of building it.
- No change to the worker or the chart templates.

## 0.1.0 (2026-12-04)

- First release of Stafett: self-hosted webhook delivery on your own Postgres.
- One image, `ghcr.io/janbjorge/stafett`. Its command picks the role: `enqueue` serves the HTTP API, `deliver` sends the deliveries, `setup` installs schema `stafett`.
- `POST /enqueue` answers `202` only after the job is committed to Postgres.
- Deliveries are signed with Standard Webhooks when a signing secret is set.
- Timeouts, connection errors, `429`, and `5xx` retry with exponential backoff. Any other response outside `2xx`, or a job out of attempts, goes to pgqueuer's dead-letter queue, where you can replay it.
- Delivery is at-least-once: a job is typically delivered once. Receivers dedupe on `webhook-id`.
- Five settings: `DATABASE_URL`, `STAFETT_SIGNING_SECRET`, `STAFETT_MAX_DELIVERY_ATTEMPTS`, `STAFETT_DELIVERY_TIMEOUT_SECONDS`, `STAFETT_CONCURRENCY`.
- Helm chart `stafett-worker` 0.1.0.
- Docker Compose quickstart in `examples/quickstart`.
- Python apps on pgqueuer can enqueue a delivery inside their own transaction: see "Enqueue in your own transaction" in `docs/reference.md`.
