# Self-hosted MVP plan

**Date:** 2026-10-24
**Status:** binding; ADR 0001 accepted 2026-10-24. It replaces the hosted
old ADRs 0024 (hosted relay is the product) and 0026 (proprietary source).

## The product in one sentence

One image on your own Postgres: `POST /enqueue` a URL and a payload,
and Stafett delivers a signed HTTPS POST with retries, backoff, and a
dead-letter queue. Nothing leaves your network.

```text
your app ── POST /enqueue {url, payload} ──► stafett, STAFETT_ROLE=api
                                               | commit, then 202
                                        your Postgres (schema "stafett")
                                               | LISTEN + SKIP LOCKED
                                        stafett, STAFETT_ROLE=worker
                                               | signed POST, retries, backoff, DLQ
                                               v
                                        destination URL
```

Pitch to test: "QStash, in your own cluster, on the Postgres you already
run." The difference from hosted relays: payloads and destinations stay in
the customer's network, and there is no per-message bill to a third party.
We do not claim transactional enqueue (ADR 0001).

## MVP scope

### In

1. **HTTP interface.** It works from any language with an HTTP client.
   - The existing routes, single-tenant (ADR 0004): `POST /enqueue`,
     `GET /jobs/{job_id}`, `DELETE /jobs/{job_id}`, `GET /healthz`.
   - `POST /enqueue` writes one job with pgqueuer's own `Queries.enqueue`
     (entrypoint `stafett.deliver`). The payload is the `DeliveryEnvelope`
     JSON. It answers `202` only after the commit; `409` dedupe, `422`
     invalid, `503` database failure.
   - No authentication in the MVP; the port stays inside the customer's
     network. Opt-in auth through configuration is planned.
   - Replay, cancel, and inspection: pgqueuer's own `pgq` tools and
     `pgq web`, shipped in the image. No Stafett SQL functions, views, or
     roles.
2. **Worker.** One image, two roles, chosen by the required
   `STAFETT_ROLE` (no default). `api` serves the HTTP API. `worker` runs
   the pgqueuer entrypoint, delivery, and `RetryPolicy`, plus Standard
   Webhooks signing with one secret from the environment, and serves only
   `/healthz`. Configuration is environment variables only: one
   `DATABASE_URL`, `STAFETT_ROLE`, `STAFETT_SIGNING_SECRET` (worker),
   `STAFETT_LICENSE_KEY`, and the retry/timeout settings.
3. **Schema install and upgrade.** pgqueuer's own `pgq upgrade`, run by a
   Helm `pre-install,pre-upgrade` hook Job (a one-shot service in compose).
   Stafett ships no SQL and no migration runner (ADR 0004):
   - It creates everything on an empty database, is a no-op on a current
     one, and holds its own advisory lock.
   - pgqueuer objects go into the `stafett` schema through `PGQUEUER_SCHEMA`,
     with `PGQUEUER_CHANNEL=stafett_ch_pgqueuer`. This avoids clashing with a
     customer's own pgqueuer.

4. **Packaging.** A container image on ghcr, a `docker-compose.yml` example,
   a plain Kubernetes manifest (one Secret, an API and a worker Deployment) for the
   quickstart, and a small Helm chart for real installs.
5. **Docs.**
   - README quickstart: run the container, `curl POST /enqueue`, see the
     delivery.
   - API reference, configuration, and operator (`pgq`) pages.
   - Verifying signatures in a receiver.
   - Keep `when-not-to-use.md`.
6. **Tests.** Every delivery path keeps a test: retry, backoff, signature,
   DLQ, and replay. Add a Postgres integration test for this path: a `202`
   from `POST /enqueue` leaves exactly one committed job that is delivered
   once, and a failed write answers an error and leaves no row.

### Out (parked, not promised)

- API authentication (planned as opt-in configuration) and bearer API
  tokens.
- SQL enqueue inside the caller's own transaction.
- The job dashboard. Park it at commit `a576927` as a later paid
  feature.
- Multi-tenancy, the `stafett_jobs` ledger, the SSE change feed, and rate
  limiting.
- Logfire. The worker logs to stdout. OTel comes later.
- Cron and schedules, secrets per destination, key rotation,
  circuit breakers, and the MCP task adapter.

### Defaults that change because the customer owns the network

- **Private-URL blocking is off by default.** Self-hosted users often call
  internal services, which is the point. `url_safety` stays behind
  `STAFETT_BLOCK_PRIVATE_URLS=true`.
- **Payloads are the customer's own data in their own database.** "Never log
  payloads" still holds for the worker.

## Epics

Detailed scope, actions, and done criteria are in `notes/self-host-epics.md`.
The MVP is free, but people register and every install has a key, so usage
is visible. Only billing is deferred (2026-10-24).

| Epic | Scope |
|---|---|
| E0 | Decide and freeze (ADRs 0001, 0002) |
| E1 | Data plane schema (`pgq upgrade`) |

| E2 | Worker: enqueue API and delivery |
| E3 | Worker license key and usage reporting |
| E4 | Cut the hosted job relay and billing |
| ES | Major simplification |
| E5 | Portal: register, keys, usage insight, operator overview |
| E6 | Packaging |
| E7 | Docs and site |
| E8 | Launch |

Deferred: P0 (Polar as the portal) and P1 (billing).

## Validation gate

Write the numbers down before launch. Measure for 90 days after launch:

- **Go:** 10+ reported deployments, issues from strangers, 500+ stars.
- **Kill:** negligible inbound after 90 days. Then fold `stafett.deliver`
  into pgqueuer as a feature.

## Charging

Deferred (2026-10-24). The MVP is free, with registration and a key per
install. Usage insight then shows who to convert. Billing (P1) switches on
prices over the data already collected, using the existing metered model
through Polar.

## Open risks

- **LISTEN behind poolers.** pgbouncer transaction mode, the Supabase pooler,
  and RDS Proxy break LISTEN. The worker takes one database URL only, so
  behind a pooler it polls on its dequeue timeout. Step 8 measures the
  latency.

- **Load on the customer's primary database.** Queue churn adds autovacuum
  work. Document the expected rate band (hundreds per second) and fillfactor
  advice.
- **pgqueuer upgrades.** `pgq upgrade` converges the customer's schema
  onto the pinned release from the Helm hook. Pin pgqueuer, and read
  `pgq upgrade --plan` against the previous release before bumping it.
- **The need may be library-sized.** Many DIY outbox-to-webhook repos exist.
  The validation gate is what answers this.
- **An unauthenticated API is an open relay inside the network.** Anyone who
  reaches the port can make the worker POST to any URL, internal services
  included, because private-URL blocking is off by default. Mitigation for
  the MVP: the docs, compose, and the Helm chart keep the port internal
  (no public Service or Ingress by default). Opt-in auth follows.
- **No transactional enqueue.** Against hosted relays the pitch is data
  locality and cost, not atomicity. If users ask for an outbox, SQL enqueue
  is the expansion.
