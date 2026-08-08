# 0004: Tenancy & hosting tiers

**Status:** accepted (2026-08-02); superseded in part by 0033 (2026-08-08) —
the paid dedicated-Postgres tier is dropped, the free-tier soft-tenancy
design now applies to every tier

## Decision

Two tiers, isolated at the database/server boundary:

```
FREE                                  PAID
one shared Stafett deploy             one Stafett + one Postgres
   │  tenants: u1,u2,…                per paying customer
   ▼                                     ▼
ONE shared free-users Postgres        dedicated Postgres server
(soft tenancy: tenant_id + keys)      (hard isolation)
```

- **Free:** single shared Postgres server. Real soft multi-tenancy required:
  mandatory `tenant_id` on every job, per-tenant API/signing keys, queries scoped
  to the authenticated tenant, per-tenant quotas, Postgres RLS as defense in depth,
  shared workers (fairness added before public free tier).
- **Paid:** dedicated Postgres server (and Stafett deployment) per customer. No
  shared tenant surface.

## Consequences

- Reopens the previously frozen "no multi-tenancy" scope **for the free tier only**.
  Paid stays single-tenant-per-deploy.
- Build order: implement Phase 0 + delivery slice single-tenant first, but put
  `tenant_id` on job records from the start so the free tier is not a retrofit.

## Why not shared queue + customer_id only

One leaked key or query bug cross-delivers between tenants. Isolation must be
enforced in storage/keys, not just a header.
