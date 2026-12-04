# 0001: Self-hosted on the customer's Postgres

**Status:** accepted (2026-10-24)

**Replaces (old numbering):** ADR 0001 (HTTP server as a separate repo, empty), 0002 (name
Stafett, empty), 0004 (tenancy and hosting tiers), 0005 (InMemoryBackend
scope), 0024 (hosted relay is the product), 0026 (source is proprietary),
0033 (one shared Postgres for every tier), 0035 (tenant id is the delivery
identifier). Read them at `a576927`.

## Context

old ADR 0024 made Stafett a hosted relay: customers `POST /enqueue` to us, and we
own the queue, the workers, and the Postgres. Hosted relays are a crowded
market (QStash, Vercel Queues, Hookdeck), and running one means holding
other people's payloads, paying their egress, and answering for abuse from
our IP range.

This ADR keeps the HTTP interface and moves everything behind it to the
customer: the queue lives in their Postgres and the container runs on their
infrastructure. Payloads never leave their network, and we run no data
plane.

A first draft of this ADR (2026-10-24, same day) made enqueue a SQL function
called inside the customer's own transaction. That was dropped: the product
is an HTTP service the customer runs, and SQL enqueue may come later as an
addition.

The current product direction is `notes/product-direction.md`; implementation
state lives in `notes/roadmap.md`.

## Decision

1. **The product is one container on the customer's Postgres.** The
   customer runs the Stafett container (the worker) in their own
   infrastructure with a `DATABASE_URL` to their own Postgres; it installs
   schema `stafett` there. Their apps enqueue over HTTP
   (`POST /enqueue`, ADR 0004). The container commits the job before it
   answers, so a `202` means the job is durable and an error means nothing
   was queued. Enqueue and delivery are separate deployments, so they
   scale apart (decided 2026-10-24). Each role is its own image,
   `stafett-enqueue` and `stafett-deliver`, built from one Dockerfile and
   sharing every layer; the role is the image's command, not an
   environment variable (decided 2026-11-03, replacing `STAFETT_ROLE`).
2. **The worker has no required connection to stafett.dev.** Delivery and
   enqueue run entirely on customer infrastructure.
3. **Future license or billing state never blocks enqueue or delivery.**
   A future paid version must not make the customer's data plane depend on
   Stafett services.
4. **No operational data leaves the customer's infrastructure in the MVP.**
   A future reporting design may send only aggregate counts and versions,
   never payloads, URLs, headers, or job ids.
5. **No tenants.** Each install serves one customer on their own database.
   There is no `tenant_id`, no shared tier, no per-tenant admission control,
   and no `stafett-tenant` header on deliveries. The portal at stafett.dev
   has customers and keys, not tenants. Its ids are minted, never chosen by
   the customer.
6. **Private-URL blocking is off by default.** Self-hosted users call
   internal services, which is often the point. `url_safety` stays behind
   `STAFETT_BLOCK_PRIVATE_URLS=true`.
7. **Air-gapped installs work in the MVP.** The worker makes no call to
   stafett.dev. Revisit this boundary only if reporting returns.
8. **The name stays Stafett.**
9. **Source license: open.** The proposal is Apache-2.0 for the whole
   repository (epics E0): a free self-hosted tool needs an OSI license to be
   adopted. old ADR 0026's all-rights-reserved notice no longer fits. Until the
   `LICENSE` file changes and #14 closes, the license is not yet decided.
   The repository is private for now, so nothing is published either way.

**Amended 2026-10-25:** license keys and usage reporting are deferred. The
decision text above reflects that current state. Any restored key or reporting
design must preserve rules 2–4.

## Consequences

- The HTTP enqueue API stays, single-tenant and served by the customer's
  container. Bearer API tokens, the job dashboard, the SSE change feed, the
  `stafett_jobs` ledger, and multi-tenancy are cut (epic E4). The dashboard
  is parked as a possible later paid feature; operators use pgqueuer's own
  tools (`pgq`, `pgq web`) meanwhile.
- The API has no authentication in the MVP. It must only be reachable
  inside the customer's network, and the docs say so. Opt-in auth through
  configuration is planned (ADR 0004).
- Enqueue is not atomic with the caller's own database writes. An app that
  commits and then calls `POST /enqueue` can lose the job if it crashes
  between the two, as with any HTTP queue. We do not claim transactional
  enqueue.
- The in-memory backend is no longer a product tier of any kind. A test fake
  may survive if a test needs one.
- Data-plane migrations append from day one: customer databases cannot be
  wiped. The portal database stays pre-alpha until it has users.
- Load lands on the customer's primary database. Docs state the expected
  rate band and autovacuum advice.
- LISTEN breaks behind transaction poolers (pgbouncer, Supabase pooler, RDS
  Proxy). The worker takes one database URL only, and it must be a direct
  connection; poolers are out of scope (decided 2026-10-24).
- A future reporting backend must receive only the aggregate data stated in
  rule 4; it is not part of the MVP.

- Validation gate before launch, over 90 days after launch: go
  at 10+ reported deployments, issues from strangers, 500+ stars; kill on
  negligible inbound, then fold `stafett.deliver` into pgqueuer.

**Amended 2026-12-03 (D1, jb):** rule 9 is decided. The license is
Apache-2.0. The code is published in a new public repository that starts
from one fresh commit, so the hosted-era history stays in this repository,
which becomes the private archive. `notes/` is not published.

**Amended 2026-12-03 (D6-D):** `STAFETT_BLOCK_PRIVATE_URLS` and `url_safety`
are removed. The check resolved DNS once and the HTTP client resolved it
again, so a host that changed its answer got through. Egress control is the
platform's job: a Kubernetes egress NetworkPolicy or the host firewall.

**Amended 2026-12-03 (D6-O):** one image, `ghcr.io/janbjorge/stafett`. The
role stays the command, as decided on 2026-11-03 when it replaced
`STAFETT_ROLE`. A second image only doubled what is built, published, and
documented.

**Amended 2026-12-04 (D7):** Python apps on pgqueuer may enqueue a delivery
inside their own transaction, as `docs/reference.md` shows. For that path
only, this changes what the ADR says about in-transaction enqueue (lines
24-27, where the SQL enqueue was dropped) and about transactional claims
(lines 84-87, "We do not claim transactional enqueue"). `POST /enqueue`
stays non-transactional. The v3 envelope and the `ENGINE` names are now a
documented format: a change to either needs a new envelope version that still
reads v3, and `test_recipe_pg.py` keeps docs and code in step.

**Amended 2026-12-04 (D7 withdrawn):** Stafett is the abstraction over pgqueuer, so the docs no longer show how to enqueue with pgqueuer inside a transaction. The v3 envelope and the engine names are internal again, and `test_recipe_pg.py` is gone. The in-transaction lines above (24-27, 84-87) hold again without exception.
