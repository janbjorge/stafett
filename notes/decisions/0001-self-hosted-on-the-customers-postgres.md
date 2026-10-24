# 0001: Self-hosted on the customer's Postgres

**Status:** accepted (2026-10-24)

**Replaces (old numbering):** ADR 0001 (HTTP server as a separate repo, empty), 0002 (name
Stafett, empty), 0004 (tenancy and hosting tiers), 0005 (InMemoryBackend
scope), 0024 (hosted relay is the product), 0026 (source is proprietary),
0033 (one shared Postgres for every tier), 0035 (tenant id is the delivery
identifier). Read them at `a576927`.

## Context

old ADR 0024 made Stafett a hosted relay: customers `POST /enqueue` to us, and we
own the queue, the workers, and the Postgres. That design gave up the one
thing no hosted competitor can offer: enqueue inside the customer's own
transaction. A hosted relay is a second system, so every enqueue is a dual
write.

The research in `notes/hosted-pivot-risks.md` (at `a576927`) already named the way back: a
bring-your-own-database hybrid that keeps transactional enqueue. This ADR
goes further and moves the worker to the customer too.

The full model is `notes/self-host-model.md`. The plan and epics are
`notes/self-host-mvp-plan.md` and `notes/self-host-epics.md`.

## Decision

1. **The product is a schema and one worker.** The customer installs schema
   `stafett` in their own Postgres and runs one worker container beside it.
   They call `stafett.enqueue(url, payload, ...)` inside their transaction.
   A rollback enqueues nothing; a commit delivers.
2. **Delivery never waits on stafett.dev.** The worker verifies its license
   key offline. Usage reporting is a background loop and never runs inside
   an attempt (ADR 0002).
3. **License or billing state never blocks enqueue or delivery.** A refusal
   inside `stafett.enqueue` would roll back the customer's business
   transaction. Over quota, a revoked key, or a failed report produce
   warnings and, later, a bill. The one hard gate: the worker does not
   start without a key that has a valid signature.
4. **Only counts and versions leave the customer's infrastructure.** Usage
   buckets, worker and Postgres versions, and the replica count. Never
   payloads, URLs, headers, or job ids.
5. **No tenants.** Each install serves one customer on their own database.
   There is no `tenant_id`, no shared tier, no per-tenant admission control,
   and no `stafett-tenant` header on deliveries. The portal at stafett.dev
   has customers and keys, not tenants. Its ids are minted, never chosen by
   the customer.
6. **Private-URL blocking is off by default.** Self-hosted users call
   internal services, which is often the point. `url_safety` stays behind
   `STAFETT_BLOCK_PRIVATE_URLS=true`.
7. **Air-gapped installs are out of scope.** The worker needs outbound HTTPS
   to `api.stafett.dev` to report usage. Without it, delivery still works,
   but the install cannot be billed and logs a report error every cycle.
8. **The name stays Stafett.**
9. **Source license: open.** The proposal is Apache-2.0 for the whole
   repository (epics E0): a free self-hosted tool needs an OSI license to be
   adopted. old ADR 0026's all-rights-reserved notice no longer fits. Until the
   `LICENSE` file changes and #14 closes, the license is not yet decided.
   The repository is private for now, so nothing is published either way.

## Consequences

- The HTTP enqueue API, bearer API tokens, the job dashboard, the SSE change
  feed, the `stafett_jobs` ledger, and multi-tenancy are cut (epic E4). The
  dashboard is parked as a possible later paid feature.
- The in-memory backend is no longer a product tier of any kind. A test fake
  may survive if a test needs one.
- Data-plane migrations append from day one: customer databases cannot be
  wiped. The portal database stays pre-alpha until it has users.
- Load lands on the customer's primary database. Docs state the expected
  rate band and autovacuum advice.
- LISTEN breaks behind transaction poolers (pgbouncer, Supabase pooler, RDS
  Proxy). The worker takes a separate direct listener DSN, or polls.
- Validation gate before launch, over 90 days after launch: go
  at 10+ reported deployments, issues from strangers, 500+ stars; kill on
  negligible inbound, then fold `stafett.deliver` into pgqueuer.
