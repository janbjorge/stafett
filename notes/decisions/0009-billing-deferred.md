# 0009: Billing is deferred to the paid version

**Status:** accepted (2026-10-24)

**Replaces (old numbering):** ADR 0017 (hosted billing when monetization unlocks), 0049
(Polar is the billing provider). Read them at `a576927`.

## Context

The MVP is free (decided 2026-10-24). Customers register and every install
has a key, so usage is collected from day one (ADR 0002). Prices, checkout,
and the free-allowance handling come with the paid version (epic P1, or P0
if Polar becomes the portal). This ADR keeps the rules worth carrying so
the billing writer is not invented under pressure.

## Decision

1. **Nothing is built now.** No payment provider, no checkout, no webhook
   route, no Upgrade button in the MVP.
2. **Hosted checkout only.** Checkout and the customer portal are provider-
   hosted redirects, not embeds. Never a card form, Stripe Elements, or the
   Payment Request API on our pages.
3. **Webhooks are the source of truth.** Verify the provider's signature.
   Handlers are idempotent, because the same event may arrive twice. Never
   trust a success-redirect query string.
4. **Polar is the first provider, behind a port.** `PaymentProvider` and
   `Entitlement` live in the domain; the Polar adapter lives under
   `adapters/billing/` and is imported only from the composition root.
5. **Provider ids are opaque.** `provider_customer_id` and
   `provider_subscription_id`, never `polar_*`.
6. **Call Polar over httpx2.** Do not add the Polar SDK.
7. **Billing never stops delivery or enqueue** (ADR 0001 invariant 3).
   Over the allowance means a banner, an email, and at 2× `past_due`.

## Open

- **Who owns the meter.** old ADR 0049 said Stafett owns it and never ingests
  attempts as Polar usage events. Option P0 in `notes/self-host-epics.md`
  reverses that: a relay turns running totals into Polar events. Decide
  when the paid version starts.
- **The self-hosted price.** The hosted $8 per million attempts and $0.30/GB
  assumed we paid for compute and egress. Self-hosted, the customer does.
  `notes/self-host-model.md`, open decision 1.

## Consequences

- The hosted billing code (`domain/billing.py`, `PriceBook`,
  `BillingSnapshot`) is cut with the relay and restored from `a576927` when
  P1 starts.
- The price list lives in `domain/billing.py` (`PriceBook`) until then. The
  hosted cost model behind it (`notes/pricing/`) is at `a576927`.
