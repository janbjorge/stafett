# Self-hosted MVP plan

**Date:** 2026-10-24
**Status:** proposal. Becomes binding once ADR 0050 is accepted.
**Supersedes, if accepted:** ADR 0024 (hosted relay is the product), ADR 0026 (proprietary source).

## The product in one sentence

A schema in your own Postgres and one worker container: call
`stafett.enqueue()` inside your transaction, and Stafett delivers a signed
HTTPS POST with retries, backoff, and a dead-letter queue.

```text
your app: BEGIN; INSERT order ...; SELECT stafett.enqueue(url, payload); COMMIT;
                                   |
                            your Postgres (schema "stafett")
                                   | LISTEN + SKIP LOCKED
                         stafett worker (one container)
                                   | signed POST, retries, backoff, DLQ
                                   v
                            destination URL
```

Pitch to test: "pg_net that actually retries." The moat is transactional
enqueue. No hosted competitor can offer it, because they are a separate system.

## MVP scope

### In

1. **SQL interface.** It works from any language and needs no client library.
   - `stafett.enqueue(url text, payload jsonb, delay interval DEFAULT '0',
     dedupe_key text DEFAULT NULL) RETURNS bigint` inserts one row into
     pgqueuer's queue table (entrypoint `stafett.deliver`). The payload is the
     `DeliveryEnvelope` JSON. The existing pgqueuer trigger sends NOTIFY.
   - `stafett.replay(id bigint) RETURNS boolean` uses the same `UPDATE` as
     pgqueuer's `requeue_jobs`, plus the log row. Only `failed` rows qualify.
   - Views:
     - `stafett.pending`: queued, picked, and retrying jobs.
     - `stafett.dead`: `status = 'failed'`, with the last error from the log.
     - `stafett.attempts`: reads the append-only log.
   - Access uses Postgres `GRANT`. There are no tokens and no accounts.
2. **Worker.** The existing pgqueuer entrypoint, `DeliveryService`, and
   `RetryPolicy`, plus Standard Webhooks signing with one secret from the
   environment. Configuration is environment variables only: `DATABASE_URL`,
   optional `LISTENER_DATABASE_URL`, `STAFETT_SIGNING_SECRET`, and the
   retry/timeout settings.
3. **Schema install and upgrade.** The worker applies numbered SQL files at
   startup:
   - It holds `pg_advisory_lock`, so only one replica migrates.
   - It records versions in `stafett.schema_version`.
   - pgqueuer objects go into the `stafett` schema through `PGQUEUER_SCHEMA`
     (verified in `pgqueuer/domain/settings.py`). This avoids clashing with a
     customer's own pgqueuer.
   - Migrations append from here on. Editing `0001` in place ends here.
4. **Packaging.** A container image on ghcr, a `docker-compose.yml` example,
   and a plain Kubernetes manifest (one Secret, one Deployment). No Helm.
5. **Docs.**
   - README quickstart: run the container, call `enqueue`, see the delivery.
   - SQL reference and configuration pages.
   - Verifying signatures in a receiver.
   - Rework of tutorial 03 (outbox from any language).
   - Keep `when-not-to-use.md`.
6. **Tests.** Every delivery path keeps a test: retry, backoff, signature,
   DLQ, and replay. Add a Postgres integration test for this path: SQL
   `enqueue` in a rolled-back transaction delivers nothing, and the same call
   in a committed transaction delivers once.

### Out (parked, not promised)

- HTTP enqueue API and bearer API tokens.
- The job dashboard. Park it on the `hosted-final` tag as a later paid
  feature.
- Multi-tenancy, the `stafett_jobs` ledger, the SSE change feed, and rate
  limiting.
- Logfire. The worker logs to stdout. OTel comes later.
- Helm chart, cron and schedules, secrets per destination, key rotation,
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
| E0 | Decide and freeze (ADRs 0050, 0051) |
| E1 | Data plane SQL |
| E2 | Worker delivery |
| E3 | Worker license key and usage reporting |
| E4 | Cut the hosted job relay and billing |
| ES | Major simplification |
| E5 | Portal: register, keys, usage insight, operator overview |
| E6 | Packaging |
| E7 | Docs and site |
| E8 | Launch |

Deferred: P0 (Polar as the portal) and P1 (billing).

## Validation gate

Write the numbers down before launch. Reuse the brief's 90-day frame:

- **Go:** 10+ reported deployments, issues from strangers, 500+ stars.
- **Kill:** negligible inbound after 90 days. Then fold `stafett.deliver`
  into pgqueuer as a feature, as the brief already prescribes.

## Charging

Deferred (2026-10-24). The MVP is free, with registration and a key per
install. Usage insight then shows who to convert. Billing (P1) switches on
prices over the data already collected, using the existing metered model
through Polar.

## Open risks

- **LISTEN behind poolers.** pgbouncer transaction mode, the Supabase pooler,
  and RDS Proxy break LISTEN. Mitigation: a direct listener DSN, or polling.
  Step 8 checks this.
- **Load on the customer's primary database.** Queue churn adds autovacuum
  work. Document the expected rate band (hundreds per second) and fillfactor
  advice.
- **pgqueuer upgrades.** pgqueuer's schema upgrades have to run inside our
  versioned runner. Pin pgqueuer, and ship its upgrade SQL as our own
  numbered file.
- **The need may be library-sized.** Many DIY outbox-to-webhook repos exist.
  The validation gate is what answers this.
