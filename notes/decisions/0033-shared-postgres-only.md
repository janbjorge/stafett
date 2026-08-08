# 0033: One shared Postgres for every tier

**Status:** accepted (2026-08-08)

## Decision

The dedicated-Postgres-per-paying-customer model from ADR 0004 is scrapped.
Every tenant, free or paid, runs on the one shared Postgres behind the one
shared Stafett deployment. Isolation is soft tenancy everywhere: mandatory
`tenant_id` on every row, bearer tokens scoped to a tenant, queries scoped to
the authenticated tenant, per-tenant admission control (ADR 0030), and
Postgres RLS as defense in depth when it lands.

Paid tiers differentiate on limits and features, not infrastructure:
higher `STAFETT_ENQUEUE_RATE_PER_MINUTE` / `STAFETT_MAX_ACTIVE_JOBS_PER_TENANT`
style quotas, retention, support. Not a private database.

## Why

- **Operational reality.** One operator. A fleet of per-customer Fly apps and
  Postgres clusters is a provisioning, migration, monitoring, and teardown
  burden that dwarfs the product itself. Every schema change would fan out to
  N databases.
- **The soft-tenancy work is already done and load-bearing.** `tenant_id` is
  on every table, token auth scopes every query, and admission control
  (ADR 0030 layer 1) caps what any tenant can do to the shared queue. The
  dedicated tier duplicated that safety instead of relying on it.
- **Billing gets simpler.** ADR 0017's hardest step was "subscription active,
  now provision a dedicated Fly app + Postgres". With one deployment, an
  entitlement change is a quota update in a table, not an infrastructure
  workflow.
- **Nothing built depends on the dedicated tier.** It existed only in notes;
  scrapping it deletes future work, not code.

## What this does NOT change

- The MVP gates (roadmap "Road to MVP") are untouched; they already targeted
  the single shared Postgres.
- Dispatch fairness timing (ADR 0030 layer 2) still gates the public free
  tier. If anything it matters more now, since paid tenants share the queue
  too.
- The hard-isolation concern that motivated ADR 0004 ("one leaked key or
  query bug cross-delivers between tenants") is real and is now carried
  entirely by the soft-tenancy controls. Postgres RLS moves from
  nice-to-have to planned before paid tenants onboard.

## Relation to earlier ADRs

- **0004** superseded in part: the free-tier soft-tenancy design stands and
  now applies to everyone; the paid dedicated-Postgres tier is dropped.
- **0017** consequences: the provisioning step of the billing flow
  (active -> ensure dedicated Fly app + Postgres) is obsolete; billing maps
  to entitlements/quotas on the shared deployment. Rewrite when billing is
  actually built.
- **0030** unchanged; its layer-2 fairness argument gets stronger because
  the shared queue is now the only queue.
- The bring-your-own-database hybrid in `notes/hosted-pivot-risks.md` stays
  a research note, not a plan.
