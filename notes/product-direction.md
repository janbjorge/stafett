# Product direction

**Current as of:** 2026-11-03
**Status:** current direction. For implementation state, use the Session
handoff in `roadmap.md`. ADRs remain the normative architecture record.

## Product

Stafett is a self-hosted HTTP callback queue on the customer's Postgres.
Applications call `POST /enqueue` on an API deployment they run. After the
job commits, Stafett returns `202`; a worker deployment sends a signed HTTPS
POST with retries, backoff, and a dead-letter queue.

The product is at-least-once. Receivers deduplicate `webhook-id`. It does not
claim exactly-once, ordering, transactional enqueue with the caller's
database work, or workflow orchestration.

The customer owns the queue, payloads, destinations, and infrastructure.
The worker has no required connection to stafett.dev.

## Buyer and boundary

The initial buyer is a 5–50 engineer B2B SaaS, fintech, healthcare, or
platform team that already operates Postgres and wants reliable HTTP delivery
without a separate broker or managed data plane.

Stafett is not for high-throughput or multi-region queues, strict ordering,
pub/sub routing, or durable workflows. Those users should choose a broker or
workflow system.

## MVP

The MVP is free. It includes the HTTP API, separate `api` and `worker` roles,
Standard Webhooks signing, retry/backoff/DLQ, pgqueuer operator tools, and
container/Kubernetes packaging.

It excludes API authentication, SQL enqueue, dashboard, multi-tenancy,
schedules, license keys, usage reporting, and billing. License keys and usage
reporting are deferred designs, not runtime behavior.

Validate adoption for 90 days after launch. Continue only with at least 10
reported deployments, issues from strangers, and 500 stars. If inbound
interest is negligible, fold `stafett.deliver` into pgqueuer.

## Monetization

Do not choose a billing model before validation. The current hypothesis is
free Apache-2.0 core and paid support or per-install plans after adoption.
The older per-attempt and Polar design is historical input for a future paid
version, not a product commitment.

## Authority

1. `notes/roadmap.md` Session handoff: current work and next action.
2. ADR 0001, ADR 0003, and ADR 0004: product and delivery invariants.
   Amendments override earlier ADR text.
3. This document: concise product direction and scope.
4. `notes/release-plan.md`: publishing and release work.
5. `README.md` and `docs/`: public customer documentation.

Historical analysis and deferred designs must say so at their beginning.
