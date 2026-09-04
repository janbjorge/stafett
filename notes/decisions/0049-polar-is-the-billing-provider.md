# 0049: Polar is the billing provider; Stafett still owns entitlement

**Status:** accepted (2026-09-04)

**Supersedes in part:** ADR 0017 (the "prefer Polar or Lemon / Stripe fallback"
line). Hosted checkout, webhook-as-truth, and no in-app card UI still stand.

**Does not implement:** the Polar adapter, checkout CTA, or charge collection.
Those stay in GitHub issue #26. This ADR names the vendor and the seams so the
writer cannot bake Polar into the domain.

## Context

ADR 0017 left the merchant unnamed. ADR 0039 built the meter and the enqueue
gate with nothing that writes `plan` or collects a card. The published price is
usage-metered (`PriceBook` in `domain/billing.py`), the operator is in Norway,
and checkout should show Apple Pay / Google Pay without Stafett taking PCI or
VAT filings in the customer's country.

Polar is a merchant of record: hosted checkout (wallets on Polar's page, not
ours), payouts to Norway, NOK presentment, Starter is $0/month plus a cut of
collected revenue. Vipps is too narrow for the product. Direct Stripe is
cheaper per swipe and makes us the VAT office.

Leaving Polar later is a support-assisted vault copy
(https://polar.sh/docs/migrate-away): customers and saved cards move,
catalog and subscriptions are recreated, new Polar checkouts stop, payouts sit
120 days. That only works if our schema and ports are not named after Polar.

## Decision

1. **Polar is the first payment provider.** Checkout and the customer portal
   are Polar-hosted redirects. Do not embed Polar on `app.stafett.dev` (CSP,
   and Polar disables wallets on embeds until they allowlist the domain).
   Never Stripe Elements, Payment Request API, or a card form we host.

2. **Stafett owns entitlement and the meter.** `stafett_tenant_billing.plan` /
   `billing_status` / `balance_cents` and `stafett_tenant_usage` stay the
   source the enqueue gate and `/profile` read. Polar does not replace the
   meter: do not ingest delivery attempts as Polar usage events. Dual meters
   drift, and the $2 charge threshold plus "infra-failed attempts are not
   billed" cannot be expressed there.

3. **Provider ids are opaque and vendor-neutral.** Columns and fields are
   `provider_customer_id` and `provider_subscription_id`, never `polar_*`.
   The Polar adapter is the only module allowed to know they came from Polar.
   A later Stripe or Paddle adapter writes the same columns.

4. **Checkout is a port, like email.** `PaymentProvider` in `domain/billing.py`
   returns hosted URLs. `apply_entitlement` on `BillingPort` is the only write
   of plan/status/provider ids. Inbound Polar webhooks live in
   `adapters/billing/`, verify Polar's signature, map to `Entitlement`, and
   stop. Never trust a success-redirect query string. Call Polar over httpx2
   like Resend; do not add the Polar SDK.

5. **Composition root chooses the adapter.** `app.build_payment_provider`
   (when it exists) is the only import of a Polar module. Domain, job
   services, and Jinja see URLs and `Plan`, not Polar types.

6. **A swap is an adapter plus Polar's export, not a rewrite.** Recreate the
   catalog and subscriptions on the destination, align the next charge, cancel
   on Polar. Tax registrations must exist before the first charge in *our*
   name if the destination is a PSP rather than another MoR.

## Consequences

- No Polar env vars, webhook route, or Upgrade button until #26. Free-cap
  tenants still need a staff path (issue #11) before Polar is live.
- Polar on `/privacy` subprocessors when the API key is set on a deployment
  with real customers (same trigger as Logfire in ADR 0044).
- Polar Starter fees (5% + 50¢, plus international-card surcharge) are the
  cost of MoR. Do not buy Pro/Growth/Scale until sales cross their breakeven.
