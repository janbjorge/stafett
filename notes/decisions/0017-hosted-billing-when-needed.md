# 0017: Hosted billing when monetization unlocks

**Status:** superseded in part by 0049 (2026-09-04) — Polar is the named
provider. Hosted checkout, webhook-as-truth, and no card UI still stand.
Originally deferred (plan only, 2026-08-03).

Do **not** implement until Phase 6 gate hits *and* commercial demand is real
(product brief §10). This ADR is the rush checklist so we never invent checkout
or card-handling under pressure.

## Context

ADR 0004: free = shared soft tenancy; paid = dedicated Stafett + Postgres per
customer. Monetization is deferred; if growth forces paid hosting, we need a
path that:

- never puts card UI or PCI surface in Stafett
- stays outside `domain/` (adapters + ops only)
- maps cleanly onto dedicated-deploy provisioning
- can ship in days, not weeks

## Decision (locked for when we activate)

1. **Hosted checkout only.** Polar is the merchant of record (ADR 0049).
   Stripe Checkout + Customer Portal remains the fallback if we leave Polar.
   Never Stripe Elements / custom card forms.
2. **Stafett owns entitlement, not payment.** Local state:
   `tenant_id`, provider customer id, subscription id, status
   (`trialing`/`active`/`past_due`/`canceled`), `current_period_end`.
   No card numbers, tokens, or raw payment methods.
3. **Flow:** Upgrade CTA → redirect to hosted checkout → provider webhook
   (signed) → set entitlement → provision/keep dedicated Fly + Postgres.
   Cancel / update card → provider Customer Portal only.
4. **Webhooks are the source of truth.** Idempotent handlers; same event may
   arrive twice (at-least-once). Verify provider signatures; never trust
   query-string success redirects alone.
5. **Never gate a customer's dedicated deploy.** Billing gates *hosted*
   dedicated deploys and soft-tier quotas only; a paying customer's own
   deployment is not throttled by billing state. (The "core MIT" wording here is
   superseded: ADR 0026 makes the source proprietary. The billing shape is
   unchanged; only the licence is.)

## Rush implementation checklist (~1-3 days)

Order matters; stop if an earlier step is not green.

| Step | Work |
|------|------|
| 1 | Create Polar/Lemon (or Stripe) account; one product + one monthly price |
| 2 | Payment Link or Checkout Session URL with `client_reference_id=tenant_id` |
| 3 | `adapters/billing/` webhook endpoint: verify sig → upsert entitlement row |
| 4 | Ops script/job: `active` → ensure dedicated Fly app + Postgres; `canceled`/`past_due` → freeze or schedule teardown |
| 5 | Dashboard: Upgrade button (redirect) + "Manage billing" (portal URL) |
| 6 | Tests: signed webhook golden path, replay/idempotency, reject bad sig |
| 7 | Runbook: refund, failed payment grace period, manual entitle (support) |

## Non-goals (still frozen)

- In-app card forms, PCI SAQ-D surface
- Usage-based metering in v1 of billing (flat dedicated-deploy SKU first)
- Building invoices, VAT, or tax engines ourselves
- Coupling payment code into `domain/jobs`

## Trigger to activate

Unlock only when product brief §10 signals hold (hosted interest / clear paid
demand) **and** auth + callback egress are already in place (required before any
public/paid deploy). Until then: no billing tables, no provider SDKs.

## Consequences

- Provider named in ADR 0049 (Polar). Entitlement schema is
  `stafett_tenant_billing` (ADR 0039) plus opaque `provider_*` ids.
- Reuses Stafett's own webhook discipline (signed, idempotent) for inbound
  billing events, ironic but consistent.
