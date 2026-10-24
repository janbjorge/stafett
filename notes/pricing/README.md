# Hosted pricing: cost model and proposed price

**Date:** 2026-08-08
**Status:** analysis, no decision. ADRs are append-only, so this lives beside them.
**Refers to:** ADR 0004 (tenancy tiers, refuted in `notes/dedicated-pg-scaling.md` (at commit `a576927`)),
ADR 0011 (1 MiB payload cap), ADR 0017 (deferred billing),
ADR 0024 (hosted relay is the product), ADR 0030 (pgqueuer stays),
`notes/hosted-pivot-risks.md` (at commit `a576927`)

## The whole price, one sentence

> **$8 per million delivery attempts, plus $0.30 per GB delivered past the
> first GB. First 50,000 attempts every month are free.**

Two plans. Free gives you 50k attempts a month with a hard cap: past it you
get a 429, never a bill. Metered is the sentence above. There are no base
fees, no tiers, and nothing to pick or negotiate.

Three deliberate generosity choices, each checked or quantified below: the
first GB of delivered payload each month carries no data fee (71% of paying
tenants never see the fee at all); balances accrue until they reach $2 before
a card is charged, so nobody gets a $0.60 invoice; and attempts that fail
because of our own infrastructure are not billed.

## Running it

```
uv run notes/pricing/simulate.py
```

PEP 723 standalone scripts. The only dependency is tabulate for table output,
declared inline, so `uv run` handles it without touching the project
environment. Fixed RNG seed, so the numbers are reproducible. The exit code is
non-zero if any check fails, which makes this a regression test on the price
model, not just a report.

| File | What it is |
|---|---|
| `units.py` | Vendor prices with source URLs and retrieval dates, plus explicitly labelled assumptions |
| `model.py` | Cost model (bytes, DB writes, cell sizing) and the `PriceModel` candidates |
| `simulate.py` | Monte Carlo, exhaustive correctness sweeps, sensitivity analysis |

Everything below is produced by that script, with one exception: the
refutation of dedicated Postgres per paying customer is recorded in
`notes/dedicated-pg-scaling.md` (at commit `a576927`) and no longer re-run. The code that produced
it is kept as `model.dedicated_cogs_per_tenant`.

---

## 1. Cost per message is roughly flat across the whole Fly MPG lineup

```
plan            $/mo    msgs/mo capacity    $/M msgs (db only)
basic          38.00          12,150,000                  3.13
starter        72.00          16,200,000                  4.44
launch        282.00          81,000,000                  3.48
scale         962.00         202,500,000                  4.75
performance  1922.00         405,000,000                  4.75
```

Scaling a cell up buys no unit-cost improvement. Only cell fill does, which
is the economic argument for shared tenancy. It is also half of why the price
has no volume discount: there is no underlying economy of scale to pass on. A
graduated ladder ($8.00, then $7.50, then $7.00) was tried and rejected. The
steep variant priced the largest customers below COGS, and the shallow
variant only served a segment that section 3 shows we lose anyway.

The model caps the fleet at 8 cells (`MAX_CELLS`). Sizing purely by dollars
would shard across ~48 Basic clusters, which means 48 databases to patch,
back up, and migrate with one operator, so the model is not allowed to buy
savings with ops sprawl.

## 2. Retention is a cost lever, and payload retention is the expensive half

Same 100M msg/mo fleet, 2 KiB payloads:

```
policy                                            $/mo      $/M
payload 1d / history 3d / dlq 3d  (Free)        589.93     5.90
payload 3d / history 14d / dlq 30d  (Metered)   651.06     6.51
payload 7d / history 90d / dlq 90d  (add-on)   1009.78    10.10
payload 90d / history 90d / dlq 90d  (naive)   1514.92    15.15
```

Metadata (status, timings, response codes) is cheap to keep. Payloads are
not. So: keep payloads for a short replay window, keep metadata for the
advertised history window, and keep payloads for the full DLQ window only for
jobs that actually died (0.5% of them). One retention policy covers everyone
paid: payload 3d, history 14d, DLQ 30d. If someone needs more, a retention
add-on can be priced later; the add-on row shows what it costs us. This is
also a schema decision, because separate payload/history/DLQ windows do not
exist in the schema today.

## 3. The in-house crossover is why the model is this simple

Stafett is pgqueuer + Postgres + a worker, all open. The ceiling on what
anyone will pay is the cost of running it themselves: about $34/mo of infra
plus 2 to 4 hours a month of ops at $100 to 150/h, so roughly $234 to 634/mo
all-in. The assumptions are labelled in `units.py`.

```
       msgs/mo  metered $/mo  position
     1,000,000          9.21  below band: we win
    10,000,000         98.37  below band: we win
    30,000,000        296.50  inside band: contested
   100,000,000        989.96  above band: in-house wins
```

Customers big enough to earn a volume discount are the ones for whom
self-hosting is rational. A tier built for them adds complexity without
adding revenue, so there are no brackets and no Business tier. The checked
claim is that everyone in the target segment (up to 10M msgs/mo) pays less
than the cheapest credible in-house estimate.

This shape has real trade-offs. There is no base-fee MRR, so revenue is pure
usage. There is one paid retention policy. A whale who stays anyway pays more
than a bracketed ladder would have charged them.

## 4. Monte Carlo: 2,000 heavy-tailed tenants

Each tenant self-selects the cheapest admissible plan.

```
plan       tenants   revenue $/mo
Free          1097           0.00
Metered        903        7064.77

                   MRR: $    7,064.77
                  COGS: $    3,164.57
          gross margin:        55.2%
     COGS $/M messages: $        5.46
     blended price $/M: $       12.18
```

Against QStash pay-as-you-go at 2 KiB payloads, Stafett is cheaper at every
tested volume, by 14 to 39% (and by 100% at 30k messages, where QStash starts
billing and Free does not).

## 5. What the checks actually proved

The script does not assert the model is correct; it tries to break it. Three
candidate designs died this way before this one survived.

| Check | Result |
|---|---|
| 1. Rejected candidates really are unsound | Flat per-message (no data fee) loses $192/M on 1 MiB payloads. Cloud-Tasks-style 16 KiB chunking still loses at the chunk boundary. Both fail on a concrete witness, not on argument. |
| 2. Two-part tariff profitable across the whole admissible space | 5,125 payload and attempt-rate combinations, each at the metered rate, with the storage-forced-cell surcharge included in marginal cost. Zero losses; tightest margin $2.51/M. |
| 3. Free tier cost is bounded | The worst possible free tenant (50k attempts, all 1 MiB, 5 attempts each) costs $1.50/mo. The tier cannot be farmed. |
| 4. No billing cliffs | 1k to 1B messages at 2% steps: price never decreases, including across the Free/Metered boundary. Monotonicity in payload and retries holds by construction, since revenue is linear in both. |
| 5. Undercuts QStash at every tested volume | Passes at all six. |
| 6. Rate clears COGS at the largest servable fleet | The 8-cell budget caps the fleet at 1.39B msgs/mo, storage-bound, sized at 8 scale cells. The check asserts the sizing actually fits the budget. $8.00/M against $6.82/M COGS: 15% margin at the ceiling. |
| 7. Single rate absorbs early-days underfill | $9.91/M price against $7.35/M cost with cells half empty: 26% margin. With one rate there is no top bracket to hide underfill in, so the rate itself has to cover it. |
| 8. The 1 GB data allowance is bounded | A tenant filling the allowance with max-size payloads costs at most $0.14/mo, and those attempts still bill at the rate. The waiver costs ~$132/mo of MRR and removes the data fee for 71% of paying tenants. |
| Crossover (section 3) | Price at or below 10M msgs/mo stays under the cheapest in-house estimate. |

## 6. Margin: about 55% today, about 67% with the write-path fix

```
    margin, write path = 8:    55.2%  (today)
    margin, write path = 5:    67.2%  (batched attempt insert, conditional NOTIFY)
```

At the same price, cutting 8 database writes per delivered message down to 5
adds about 12 points of gross margin. The candidates: batch the attempt
insert with the status update, skip the NOTIFY trigger when no dashboard is
subscribed, and use pgqueuer's batch dequeue.
`backend/migrations/0001_schema.sql:106` fires `stafett_jobs_notify` on every
insert and status update unconditionally; that trigger is one of the eight.
Growing past the 1.39B msgs/mo ceiling also requires this work rather than
more cells.

The other lever, priced in `units.py` (`SELF_MANAGED_PLANS`) but not
recommended: Fly's managed premium is large. MPG `launch` with 8 GB is
$282/mo while a plain `shared-cpu-4x` machine with the same 8 GB is $44.44.
Self-managing Postgres would cut COGS a lot and hand back exactly the ops
burden shared tenancy exists to reduce.

## 7. Assumptions, and what would change the answer

The load-bearing assumption is `PgPlan.assumed_write_tps`, the sustained
write transactions per second each plan can hold. It is not vendor-published,
and pgqueuer has not been benchmarked on shared-2x. Section 5a sweeps it 10x
each way:

```
  tps mult    COGS $/mo      $/M   margin @ rate
     0.50x       993.06     9.93         -24.1%
     1.00x       651.06     6.51          18.6%
     2.00x       337.06     3.37          57.9%
```

If real throughput is half the assumption, the $8 rate is underwater at fleet
scale. Benchmark pgqueuer on a Basic cell before publishing a price. The
shared-vs-dedicated conclusion is not exposed to this; see
`notes/dedicated-pg-scaling.md` (at commit `a576927`).

The other assumptions all lean in the direction that makes cost look higher:
storage amplification 1.6x, provisioning headroom 2x, peak-to-mean 4x, target
utilisation 50%, dead-job rate 0.5%, one worker sustaining 50 concurrent
deliveries. Competitor prices were retrieved 2026-08-08 and move often;
re-verify before publishing any comparison.

## 7a. The $2 billing threshold, and why not $5 or $1

Unlike the rest of this file, this section is **not yet backed by a check in
`simulate.py`** — the model has no payment-processor fee and no churn, so it
cannot see this tradeoff at all. The numbers below come from a scratch probe
over the same population; treat them as indicative, not proved.

A threshold does not lose revenue, it defers it. Real loss has two sources
that pull in opposite directions: a lower threshold means more charge events
and so more fixed per-transaction fee, while a higher threshold means more
tenants churn holding an uncollected balance. Assuming Stripe standard US card
pricing (2.9% + $0.30), share of gross actually kept:

```
                 median ~30k msgs/mo         hobby-skewed, median ~3k
  threshold    6 mo    12 mo    24 mo      6 mo    12 mo    24 mo
     $1       94.2%    94.3%    94.4%     86.2%    87.1%    87.4%
     $2       94.4%    94.7%    94.8%     85.9%    88.5%    89.5%
     $5       93.5%    94.6%    95.1%     79.0%    85.7%    89.3%
```

$2 is best or within 0.3pp of best in all six cells, which is why it is the
number. $5 is materially bad only where tenants are both small and short-lived
(16% of gross written off at 6-month lifetimes on the hobby population). $1
overshoots: fee drag rises faster than write-off falls.

Two caveats. Tenant lifetime is the variable that actually decides this and we
have no data on it, so the choice rests on an unmeasured parameter. And the
whole effect is second-order: on a hobby-skewed population, moving the free
tier from 50k to 10k attempts is worth about +31% of net revenue, against
about +1.6% for moving the threshold from $5 to $1. If small tenants turn out
to be the main population, the free tier is the lever, not the threshold —
but the 50k figure is a deliberate positioning choice against QStash's ~30k
(see `model.py`), so that is a go-to-market decision rather than a maths one.

To make this section checkable, `units.py` needs a payment-processor fee and
the model needs a churn or lifetime parameter. Neither exists today.

### The threshold reads as a discount, and it is not one

A deferred balance is not a free month. The threshold decides when a card is
charged, never what a tenant owes. That holds up fine in the model, where
`PriceModel.revenue` returns the full amount either way, and falls over on the
pricing page.

`pricing.html` has a "What a month costs" table whose first row is $0.00
(30,000 messages: Free plan, hard cap, never billed at all) and whose second is
$0.52 (100,000 messages: Metered, billed in full, collected as one $2.08 charge
every fourth month). Two different kinds of number in one column. A reader who
takes the first zero as the pattern reads the second as "too small to bother
billing" and concludes small senders are effectively free. They are not. That
tenant pays about $6.24 a year.

This is written down because it caught a reader who already knew the model,
which is a decent signal it will catch customers. The page now says so outright:
a line under the table marks which rows are actually free, and the
billing-policy bullet spells out that accruing defers a charge rather than
waiving it, and that $2 is therefore the smallest invoice we can send.

One related snag on that page is still open. The table's 30,000 and 100,000 rows
straddle the Free cap without marking it, and the cap is not where a reader of
that column would put it: 50,000 attempts is 43,478 messages at 1.15 attempts
each, not 50,000 messages.

## 8. Where this leaves the ADRs

Nothing is decided here, but the numbers point at:

- ADR 0004's paid tier is refuted (`notes/dedicated-pg-scaling.md` (at commit `a576927`)). Shared
  cells for paid; dedicated becomes a priced enterprise SKU.
- ADR 0030's fairness schedule moves. With paying tenants on shared cells,
  noisy neighbours affect paying customers, so dispatch fairness is a
  paid-launch blocker rather than a free-tier one.
- ADR 0017's "flat SKU first, no usage metering in v1" is incompatible with
  this model, which is usage-metered by construction.
- A retention policy needs writing down (section 2). It is worth about 2.3x
  on storage versus naive uniform retention, and the schema has none today.
- The write path is now a pricing concern (section 6).
- The model prices delivery but not collection: no payment-processor fee in
  `units.py`, no churn or tenant-lifetime parameter anywhere. Section 7a is
  prose for that reason. Both are small additions and would make the billing
  threshold a checked number rather than an asserted one.

Next step, if this direction is accepted: benchmark pgqueuer write throughput
on a Basic cell, then draft the ADR. The benchmark is the one number that can
invalidate the price level.
