# 0039: Usage meter and the enqueue billing gate

**Status:** accepted (2026-08-09)

**Supersedes in part:** ADR 0017 ("no billing tables, no usage metering in v1")

## Context

`/pricing` and `notes/pricing/README.md` publish a usage-metered price: $8 per
million delivery attempts, $0.30 per GB delivered past the first GB, the first
50,000 attempts each month free, and a $2 threshold below which a balance
accrues instead of being charged. The free tier is advertised as a **hard cap**:
past it a tenant gets a 429, never a bill.

None of that was enforceable. There was no per-tenant usage anywhere, and the
control plane had no billing page, so the published cap was a promise nothing
could keep. ADR 0017 planned a flat dedicated-deploy SKU with no metering, which
`notes/pricing/README.md` §8 already recorded as incompatible with the price
that was actually published.

The enqueue path is the constraint on the design. It answers "may this tenant
add work?" on every request, so whatever it reads has to be a fixed-cost lookup
rather than an aggregate over a tenant's history.

## Decision

**1. Two counters, in one row per tenant per calendar month.**
`stafett_tenant_usage` holds `attempts` and `delivered_bytes`, keyed by
`(tenant_id, period)` where `period` is the first UTC day of the month.

Not aggregated from `pgqueuer_log` on demand: pgqueuer prunes that log into
`pgqueuer_statistics`, so a month-to-date count from it silently loses its own
history, and it is the wrong shape for a per-request read.

**2. A surrogate primary key, with `(tenant_id, period)` as a unique
constraint.** The pair is still the only access path and is what the meter's
`ON CONFLICT` targets — without the unique constraint one tenant could
accumulate two rows for one month and halve its measured usage. Identity
column, not `serial`
(https://wiki.postgresql.org/wiki/Don%27t_Do_This).

**3. Metered on each delivery attempt, in the worker.** `DeliveryService` takes
an optional `UsageMeterPort` and writes one upsert per attempt, after the
attempt is recorded and outside its transaction. Retries count, because the
price bills attempts and every try does the same work. `delivered_bytes` is the
request body the transport actually sent, carried back on `CallbackResult`, so a
resent payload counts again and an attempt that never left the process costs an
attempt and no data.

**4. The counters are meters, not an invoice.** A worker killed mid-attempt
undercounts by whatever was in flight. That is the correct direction of error
for both uses: the gate never refuses someone who is under their cap, and the
page never overstates what is owed.

**5. Plan and balance live in `stafett_tenant_billing`,** one row per tenant:
`plan` (`free` | `metered`), `billing_status` (`ok` | `past_due`), and
`balance_cents`. Lazily created — a tenant with no row reads as the free-plan
defaults, so nothing has to write before the first enqueue can be judged. Money
is integer cents, never Postgres `money`, which carries no currency and rounds
to the server's `lc_monetary`.

**6. The gate blocks enqueue only.** `BillingGatedJobService` wraps the API
path's `JobServicePort` and refuses when the tenant is `past_due` (402) or is on
the free plan at its attempt cap (429). Work already accepted keeps delivering.
Like ADR 0030's limits, the check is read-then-insert, so concurrent enqueues
can overshoot by a few jobs.

429 rather than 402 for the cap, because the cap is not an unpaid invoice: it
clears on its own when the month rolls over, and the pricing page already
promises that code.

**7. `LimitedJobService` (ADR 0030) stays outside the billing gate,** so a
flooding tenant is turned away by the cheap counters before the billing lookup
runs.

**8. The dashboard reads the same state the gate does.** `/app/profile` renders
`BillingSnapshot`: month-to-date attempts and bytes, the free-allowance meter,
the accrued amount, the balance brought forward, and the total owed. There is no
provider integration, so the page starts no checkout and changes no plan, and it
says outright that nothing can charge a card during the preview.

## What this does not do

- **No payment provider.** ADR 0017's hosted-checkout shape (merchant of record,
  signed webhooks, entitlement from webhooks) is still the plan and still
  unbuilt. Nothing writes `plan`, `billing_status`, or `balance_cents` yet;
  they exist so the gate and the page have a shape to read.
- **Cron fires are not gated.** `ScheduleService` uses the unlimited service by
  ADR 0030's reasoning (a throttled tick silently drops occurrences), so a
  tenant at its cap can still enqueue through a schedule. Bounded by the
  schedules a tenant has, but it is a real hole and it closes when a decision
  exists about what a skipped occurrence should do.
- **Infra-caused failures are still billed.** The price says attempts that fail
  because of our own infrastructure are not billed. The meter cannot yet tell
  our fault from the destination's, so it counts every attempt.
- **Nothing resets or rolls a period over.** A new month is simply a new row;
  no job carries a balance forward, because nothing computes one yet.

## Consequences

- One extra write per delivery attempt, on a path `notes/pricing/README.md` §6
  already flags as write-heavy (8 writes per delivered message, ~12 points of
  gross margin available from getting it to 5). This adds a ninth. It is a
  single-row upsert on a primary-key conflict, and it is the write that makes
  the published price collectable at all, but it belongs in that section's
  budget when the write path is optimised.
- The free cap becomes real, which makes it load-bearing: `PriceBook` in
  `domain/billing.py` is now the one place the rate lives, and a change there
  changes both what the page quotes and what the gate enforces. The pricing page
  is still hand-written prose and can drift from it.
- `notes/pricing/README.md` §7a's billing threshold ($2) is asserted here as a
  displayed constant, not enforced: no charge exists to hold back.
