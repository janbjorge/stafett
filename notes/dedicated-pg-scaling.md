# Dedicated Postgres per paying customer does not scale

**Date:** 2026-08-08
**Status:** finding, recorded. ADR 0004's paid tier ("one Postgres server and
one Stafett deploy per paying customer") is refuted by the numbers below; a
superseding ADR is still to be written.
**Derivation:** `notes/pricing/` — the figures here were produced by
`model.dedicated_cogs_per_tenant` in `notes/pricing/model.py` against the same
seeded tenant population the pricing simulation uses (`SEED = 20260808`).

## The problem in one paragraph

Dedicated infrastructure has a fixed floor per customer, while revenue is
per-message and heavy-tailed. Fly Managed Postgres Basic is $38.00/mo; add one
un-redundant API machine and one worker machine — the most charitable dedicated
configuration that still works — and every customer costs **$58.56/mo whether
they send one message or a million**. The median tenant sends ~31k
messages/month, which is worth a few dollars. No price fixes this, because the
cost does not depend on usage and the revenue does.

## The numbers

Pooling is the entire saving, and dedicated forbids pooling:

| tenants | shared $/mo | dedicated $/mo | ratio |
|---:|---:|---:|---:|
| 10 | 74.38 | 585.57 | 7.9x |
| 100 | 82.29 | 5,855.75 | 71.2x |
| 2,000 | 1,116.46 | 117,114.94 | 104.9x |

On the simulated 2,000-tenant heavy-tailed population (903 paying tenants under
the Free + Metered ladder), dedicated infrastructure costs **$53,631/mo against
$7,196/mo of revenue — a gross margin of -645%**, before a single hour of
labour. The infra bill alone is roughly 7.5x all revenue.

## Why this conclusion is safe before any benchmark

The pricing model's one unbenchmarked assumption is Postgres sustained write
TPS. The shared-vs-dedicated comparison was swept 10x in each direction on that
assumption and shared never lost — by between roughly 12x and 316x. Whatever
the benchmark says, it moves *price levels*, not this conclusion.

## What survives

Dedicated is viable only as a bespoke enterprise SKU priced above its own floor
(> $58.56/mo plus its own ops allowance) for customers who need isolation as a
feature. It cannot be the default paid shape.

## Follow-ups

- Write the ADR that supersedes ADR 0004's paid tier: shared cells for all
  paid plans, dedicated as a priced enterprise SKU.
- ADR 0030 defers dispatch fairness partly by leaning on ADR 0004's dedicated
  paid tier. With paid tenants on shared cells, noisy neighbours affect paying
  customers, so fairness becomes a paid-launch blocker rather than a free-tier
  one.
