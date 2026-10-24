# /// script
# requires-python = ">=3.14"
# dependencies = []
# ///
"""Cost model for Stafett hosted delivery, plus candidate price models.

Two things live here:

1. ``fleet_cogs`` / ``marginal_cost_per_message``: what a delivered message
   actually costs us, split into storage, egress, and amortised database cost.
2. ``PriceModel``: candidate ways to charge for it.

The model is deliberately conservative: where a number is unknown it is stated
as an assumption with a direction, so a wrong assumption fails safe (makes cost
look higher than it is, not lower).

Three structural decisions came out of running this file. None was the starting
design; each replaced a candidate that the checks in simulate.py falsified.

* Payload retention is separated from history retention. Retaining 1 MiB
  payloads for 90 days costs more per message than any defensible price. Keep
  payloads for a short replay window, keep metadata (status, timings, response
  codes) for the advertised history window, and keep payloads for the full DLQ
  window only for jobs that actually died.
* Billing is a two-part tariff: a per-attempt fee plus a per-GB data fee.
  Cost has a fixed per-message term and a per-byte term, and no single
  per-message price tracks both. Flat pricing and Cloud-Tasks-style size
  chunking were both tried and both lose money on parts of the admissible
  input space. They are kept in this file as ``FLAT_PER_MESSAGE`` and
  ``CHUNKED`` so check 1 can falsify them, instead of the rejection resting
  on prose.
* There is no volume discount at all. Fly MPG's cost per million messages is
  roughly flat across its whole plan lineup, so there is no economy of scale
  to pass on; a steep ladder priced the largest customers below cost. On top
  of that, the in-house crossover section in simulate.py shows a competent
  team can self-host pgqueuer + Postgres for a few hundred dollars a month,
  and the high-volume customers a discount would court are the ones most
  likely to do that. The ladder collapsed to two plans: Free and one Metered
  rate. The crossover argument is strategic rather than provable by sweep,
  which is why it gets a table instead of a check.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from math import ceil, inf

from units import (
    EGRESS_USD_PER_GB,
    GB_DECIMAL,
    KIB,
    MACHINE_USD_PER_MONTH,
    MPG_PLANS,
    MPG_STORAGE_USD_PER_GB_MONTH,
    SECONDS_PER_MONTH,
    PgPlan,
)

TPS_NOTE = """
The load-bearing assumption in this model is `PgPlan.assumed_write_tps`. It is
not vendor-published and pgqueuer has not been benchmarked on shared-2x.
Section 5 of simulate.py sweeps it 10x in each direction. Every conclusion
survives that sweep, which is why the model is usable before the benchmark
exists. Run the benchmark before setting a public price.
"""


# ---------------------------------------------------------------------------
# Physical resource model: bytes and database work per delivered message.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ResourceModel:
    """Bytes and DB writes consumed by one delivered message.

    Non-payload byte figures are derived from the real schema in
    backend/migrations/0001_schema.sql, rounded up.
    """

    # stafett_jobs row minus payload: id, tenant_id, url, headers jsonb,
    # status, counters, 3 timestamps, tuple header.
    job_row_bytes: int = 400
    # Four indexes on stafett_jobs, each entry ~ tenant_id + key + ctid.
    job_index_bytes: int = 260
    # pgqueuer queue row + its statistics/log row, with indexes. Transient:
    # deleted on completion, so it does not accumulate over the retention
    # window. Counted in throughput, not in retained storage.
    queue_row_bytes: int = 400
    # One stafett_delivery_attempts row: disposition, status_code, error,
    # latency, response_snippet, plus 2 indexes and the UNIQUE constraint.
    attempt_row_bytes: int = 700

    # Bytes sent per delivery attempt on top of the payload: request line,
    # host, content-type, Standard Webhooks signature headers, TLS framing.
    request_overhead_bytes: int = 1_200

    # Write transactions per delivered message: job insert, pgqueuer enqueue,
    # status->delivering, attempt insert, status->delivered, pgqueuer
    # completion, plus the two triggers (touch_updated_at, notify).
    writes_per_message: int = 8

    # Fraction of jobs that exhaust retries and land in the DLQ. These keep
    # their payload for the whole DLQ window so they can be replayed.
    dead_rate: float = 0.005

    # Postgres does not store what you hand it. Bloat, WAL, fillfactor, TOAST
    # headers, index padding. 1.6x is normal steady state for a table with
    # frequent UPDATEs, with autovacuum keeping up.
    storage_amplification: float = 1.6
    # We provision more disk than we use so we never run out at 3am.
    provisioning_headroom: float = 2.0

    # Traffic is not flat. Peak second / mean second within a month.
    peak_to_mean: float = 4.0
    # Size the DB so peak load uses at most this fraction of its capacity.
    target_utilisation: float = 0.5


DEFAULT_RESOURCES = ResourceModel()

# A plausible post-optimisation resource profile: batch the attempt insert with
# the status update, drop the NOTIFY trigger for tenants with no live dashboard
# subscriber, and use pgqueuer's batch dequeue. Used for sensitivity only; the
# headline numbers all use DEFAULT_RESOURCES.
OPTIMISED_RESOURCES = ResourceModel(writes_per_message=5)


@dataclass(frozen=True)
class Retention:
    """How long each class of data is kept. This is a product decision with a
    direct, large cost consequence, which is why it is a first-class input."""

    payload_days: float  # payloads of successfully delivered jobs
    history_days: float  # status/timing/response metadata for every job
    dlq_days: float  # payloads of dead jobs, so they stay replayable

    def __post_init__(self) -> None:
        assert self.dlq_days >= self.payload_days, (
            "DLQ window must cover the payload window"
        )


def gb_months_per_message(
    payload_bytes: float,
    attempts: float,
    retention: Retention,
    res: ResourceModel = DEFAULT_RESOURCES,
) -> float:
    """Provisioned GB-months consumed by one delivered message.

    Three terms: every payload for the short replay window, dead payloads for
    the longer DLQ window, and metadata for the advertised history window.
    """
    metadata_bytes = (
        res.job_row_bytes + res.job_index_bytes + attempts * res.attempt_row_bytes
    )
    logical = (
        payload_bytes * (retention.payload_days / 30.0)
        + payload_bytes
        * res.dead_rate
        * ((retention.dlq_days - retention.payload_days) / 30.0)
        + metadata_bytes * (retention.history_days / 30.0)
    )
    return logical * res.storage_amplification * res.provisioning_headroom / GB_DECIMAL


def egress_bytes_per_message(
    payload_bytes: float,
    attempts: float,
    res: ResourceModel = DEFAULT_RESOURCES,
) -> float:
    """Bytes leaving Fly per delivered message. Ingress is not billed."""
    return attempts * (payload_bytes + res.request_overhead_bytes)


# ---------------------------------------------------------------------------
# Cell capacity: how many messages/month one Postgres cell can carry.
# ---------------------------------------------------------------------------

# ASSUMPTION: provisioned volume per cell before the operational blast radius
# of a single cell gets uncomfortable (restore time, vacuum duration). Not a
# vendor cap; Fly MPG provisions storage independently of plan size.
MAX_GB_PER_CELL = 500.0

# The ops surface is the reason shared tenancy exists, so the model is not
# allowed to "save money" by sprawling into dozens of small clusters. Every
# cell is a thing to patch, monitor, back up, restore-test, and migrate schema
# across, with one operator. Cheapest-by-dollars would pick ~48 basic cells for
# a 580M msg/mo fleet; that is 48 databases and it is not a real option.
MAX_CELLS = 8

# When a fleet is storage-bound, every MAX_GB_PER_CELL of provisioned volume
# forces one more cell whose plan fee is a database cost the $/GB storage rate
# does not capture. Priced at the cheapest plan per cell. Without this term the
# floor-price proof understates database cost for storage-heavy shapes (large
# payloads on long DLQ retention) by up to ~6x.
STORAGE_CELL_USD_PER_GB_MONTH = (
    min(p.usd_per_month for p in MPG_PLANS) / MAX_GB_PER_CELL
)


def cell_capacity_messages_per_month(
    plan: PgPlan,
    res: ResourceModel = DEFAULT_RESOURCES,
) -> float:
    """Throughput ceiling of one cell, in delivered messages per month."""
    sustainable_tps = plan.assumed_write_tps * res.target_utilisation
    mean_msg_per_second = sustainable_tps / res.writes_per_message / res.peak_to_mean
    return mean_msg_per_second * SECONDS_PER_MONTH


@dataclass(frozen=True)
class CellSizing:
    plan: PgPlan
    cells: int
    bound_by: str  # "throughput" or "storage"
    # True when no plan fits the load inside MAX_CELLS and the sizing is the
    # least-bad fallback. A fleet with this flag set is not actually servable
    # under the ops budget; consumers must not treat its cost as achievable.
    exceeds_ops_budget: bool = False

    @property
    def usd_per_month(self) -> float:
        return self.cells * self.plan.usd_per_month


def size_cells(
    messages_per_month: float,
    provisioned_gb: float,
    res: ResourceModel = DEFAULT_RESOURCES,
) -> CellSizing:
    """Pick the cheapest plan and cell count that carries this load.

    Sharding is by tenant hash into N cells of one plan. Never mixed plans:
    a mixed fleet multiplies the ops surface, which is the thing shared
    tenancy exists to avoid.
    """
    best: CellSizing | None = None
    fallback: CellSizing | None = None
    for plan in MPG_PLANS:
        by_throughput = ceil(
            messages_per_month / cell_capacity_messages_per_month(plan, res)
        )
        by_storage = ceil(provisioned_gb / MAX_GB_PER_CELL)
        cells = max(1, by_throughput, by_storage)
        sizing = CellSizing(
            plan=plan,
            cells=cells,
            bound_by="storage" if by_storage > by_throughput else "throughput",
        )
        if fallback is None or sizing.cells < fallback.cells:
            fallback = sizing  # biggest plan, if nothing fits under MAX_CELLS
        if cells > MAX_CELLS:
            continue
        if best is None or sizing.usd_per_month < best.usd_per_month:
            best = sizing
    if best is not None:
        return best
    assert fallback is not None
    # Nothing fits inside MAX_CELLS: return the least-bad sizing, flagged, so
    # callers cannot mistake an unservable fleet for an achievable cost.
    return replace(fallback, exceeds_ops_budget=True)


# ---------------------------------------------------------------------------
# Compute (API + worker machines) alongside the database.
# ---------------------------------------------------------------------------

# ASSUMPTION: one shared-cpu-2x/2GB worker sustains 50 concurrent in-flight
# HTTP deliveries -> ~50 msg/s at 1s mean callback latency.
WORKER_MSG_PER_SEC = 50.0
WORKER_COST = MACHINE_USD_PER_MONTH[("shared-cpu-2x", 2048)]
API_COST = MACHINE_USD_PER_MONTH[("shared-cpu-1x", 1024)]
MIN_API_MACHINES = 2  # redundancy, regardless of load
MIN_WORKER_MACHINES = 2


def compute_cost_usd_per_month(
    messages_per_month: float,
    res: ResourceModel = DEFAULT_RESOURCES,
) -> float:
    peak_msg_per_sec = messages_per_month / SECONDS_PER_MONTH * res.peak_to_mean
    workers = max(MIN_WORKER_MACHINES, ceil(peak_msg_per_sec / WORKER_MSG_PER_SEC))
    apis = max(MIN_API_MACHINES, ceil(peak_msg_per_sec / (WORKER_MSG_PER_SEC * 4)))
    return workers * WORKER_COST + apis * API_COST


# ---------------------------------------------------------------------------
# Whole-fleet COGS.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Cogs:
    database: float
    storage: float
    egress: float
    compute: float
    messages_per_month: float
    sizing: CellSizing | None = None

    @property
    def total(self) -> float:
        return self.database + self.storage + self.egress + self.compute

    @property
    def usd_per_million(self) -> float:
        if self.messages_per_month <= 0:
            return inf
        return self.total / self.messages_per_month * 1_000_000


def fleet_cogs(
    messages_per_month: float,
    mean_payload_bytes: float,
    mean_attempts: float,
    retention: Retention,
    res: ResourceModel = DEFAULT_RESOURCES,
) -> Cogs:
    """Total monthly cost to serve a whole fleet on shared cells."""
    provisioned_gb = messages_per_month * gb_months_per_message(
        mean_payload_bytes, mean_attempts, retention, res
    )
    sizing = size_cells(messages_per_month, provisioned_gb, res)
    egress_gb = (
        messages_per_month
        * egress_bytes_per_message(mean_payload_bytes, mean_attempts, res)
    ) / GB_DECIMAL
    return Cogs(
        database=sizing.usd_per_month,
        storage=provisioned_gb * MPG_STORAGE_USD_PER_GB_MONTH,
        egress=egress_gb * EGRESS_USD_PER_GB,
        compute=compute_cost_usd_per_month(messages_per_month, res),
        messages_per_month=messages_per_month,
        sizing=sizing,
    )


def dedicated_cogs_per_tenant(
    messages_per_month: float,
    mean_payload_bytes: float,
    mean_attempts: float,
    retention: Retention,
    res: ResourceModel = DEFAULT_RESOURCES,
) -> Cogs:
    """ADR 0004's paid tier: one Postgres AND one Stafett deploy per customer.

    Same physics, no pooling: the customer occupies a whole cell and a pair of
    machines however little traffic they send. Charged the smallest MPG plan
    and a single un-redundant API + worker pair, which is the most charitable
    dedicated case that still works.

    Not exercised by simulate.py anymore: the dedicated-per-tenant shape is
    refuted and the finding is recorded in notes/dedicated-pg-scaling.md (at commit a576927) and
    the README. Kept so those numbers stay reproducible from code.
    """
    provisioned_gb = max(
        10.0,  # smallest sane provisioned volume
        messages_per_month
        * gb_months_per_message(mean_payload_bytes, mean_attempts, retention, res),
    )
    sizing = size_cells(messages_per_month, provisioned_gb, res)
    egress_gb = (
        messages_per_month
        * egress_bytes_per_message(mean_payload_bytes, mean_attempts, res)
    ) / GB_DECIMAL
    return Cogs(
        database=sizing.usd_per_month,
        storage=provisioned_gb * MPG_STORAGE_USD_PER_GB_MONTH,
        egress=egress_gb * EGRESS_USD_PER_GB,
        compute=API_COST + WORKER_COST,
        messages_per_month=messages_per_month,
        sizing=sizing,
    )


# ---------------------------------------------------------------------------
# Marginal cost of a single message, used for the floor-price proof.
# ---------------------------------------------------------------------------


def worst_cell_usd_per_million(
    res: ResourceModel = DEFAULT_RESOURCES,
    *,
    min_fill: float = 1.0,
) -> float:
    """Worst amortised per-message database rate we can be exposed to.

    Not the max over the whole plan lineup: ``size_cells`` never selects the
    expensive plans, so including them would set an artificially high floor.
    This is the max over the plans the optimiser really picks, swept across
    every fleet scale.

    ``min_fill`` is the assumed cell occupancy. At 1.0 (full cells) this is
    the rate that applies at fleet scale, so it is the right input for the
    floor-price proof. Pass a lower value to price the underfill penalty a
    small early-days fleet pays, which is checked separately.
    """
    worst = 0.0
    scale = 1_000.0
    while scale <= 10_000_000_000:
        sizing = size_cells(scale, provisioned_gb=0.0, res=res)
        capacity = sizing.cells * cell_capacity_messages_per_month(sizing.plan, res)
        billable = max(capacity * min_fill, min(scale, capacity))
        worst = max(worst, sizing.usd_per_month / billable * 1_000_000)
        scale *= 2
    return worst


def marginal_cost_per_message(
    payload_bytes: float,
    attempts: float,
    retention: Retention,
    res: ResourceModel = DEFAULT_RESOURCES,
    *,
    db_usd_per_million: float,
) -> float:
    """Cost of one more message at the margin, in USD.

    Storage is charged at the MPG per-GB rate PLUS the storage-forced-cell
    surcharge: a storage-bound fleet buys whole extra cells, and their plan
    fee has to be carried by the bytes that forced them.
    """
    storage = gb_months_per_message(payload_bytes, attempts, retention, res) * (
        MPG_STORAGE_USD_PER_GB_MONTH + STORAGE_CELL_USD_PER_GB_MONTH
    )
    egress = (
        egress_bytes_per_message(payload_bytes, attempts, res)
        / GB_DECIMAL
        * EGRESS_USD_PER_GB
    )
    return storage + egress + db_usd_per_million / 1_000_000


# ---------------------------------------------------------------------------
# Price models.
# ---------------------------------------------------------------------------

# Billing quantum, used only by the rejected chunked candidate below.
CHUNK_BYTES = 16 * KIB


@dataclass(frozen=True)
class PriceModel:
    """Two-part tariff: one per-attempt rate plus a per-GB data fee.

    This shape is chosen because it mirrors the cost structure exactly. Serving
    one message costs a fixed amount of database work (roughly independent of
    size) plus storage and egress proportional to bytes. A single per-message
    price cannot track both, which is why the flat and chunked candidates below
    both fail the exhaustive sweep in simulate.py.

    The billed unit is the delivery attempt, because a retry costs us the same
    database work and egress as a first attempt. QStash bills the same way,
    so the competitor comparison is like-for-like.

    There are deliberately no base fees and no volume brackets. Revenue is
    linear in attempts and in bytes past the included allowance, so
    monotonicity in volume, payload size, and retries holds by construction
    rather than needing a graduated-bracket proof.
    """

    name: str
    usd_per_million_attempts: float
    usd_per_gb: float
    included_attempts: float
    retention: Retention
    hard_cap_attempts: float | None = None  # free tier: 429 past this, no overage
    # Data fee is waived below this much delivered per month. Sized so most
    # tenants never see the fee at all; check 8 bounds what the waiver costs.
    included_gb: float = 0.0
    # Rejected alternative: bill ceil(payload / chunk_bytes) units per message
    # at the attempt rate, with no separate data fee.
    chunk_bytes: int | None = None

    def fits(self, messages: float, attempts: float) -> bool:
        """Whether this plan will accept the tenant at all. Only the free tier
        refuses: it caps attempts and returns 429 rather than billing overage."""
        if self.hard_cap_attempts is None:
            return True
        return messages * attempts <= self.hard_cap_attempts

    def revenue(self, messages: float, payload_bytes: float, attempts: float) -> float:
        if messages <= 0:
            return 0.0
        units = messages * attempts
        if self.chunk_bytes is not None:
            # Rejected candidate: size priced by chunking rather than a data fee.
            units *= max(1, ceil(payload_bytes / self.chunk_bytes))
        billed = (
            max(0.0, units - self.included_attempts)
            / 1_000_000
            * (self.usd_per_million_attempts)
        )
        if self.chunk_bytes is not None:
            return billed
        gb = messages * attempts * payload_bytes / GB_DECIMAL
        data = max(0.0, gb - self.included_gb) * self.usd_per_gb
        return billed + data

    def price_per_message(self, payload_bytes: float, attempts: float) -> float:
        """Marginal price of one more message for a tenant already past its
        included allowance. This is what the floor-price proof checks."""
        rate = self.usd_per_million_attempts
        if self.chunk_bytes is not None:
            chunks = max(1, ceil(payload_bytes / self.chunk_bytes))
            return attempts * chunks * rate / 1_000_000
        return (
            attempts * rate / 1_000_000
            + attempts * payload_bytes / GB_DECIMAL * self.usd_per_gb
        )


# One metered rate. No volume brackets, deliberately.
#
# A graduated ladder (8.00 -> 7.50 -> 7.00) was tried first. Two things killed
# it. Cell economics (simulate.py section 1): on Fly Managed Postgres, cost
# per million messages is roughly flat across the whole plan lineup, so any
# discount comes out of margin rather than out of an economy of scale, and the
# steep version priced the largest customers below COGS. The in-house
# crossover: customers big enough to earn a discount can self-host pgqueuer +
# Postgres for a few hundred dollars a month, so they churn rather than
# negotiate. A tier built for customers who will leave anyway adds complexity
# without adding revenue.
METERED_USD_PER_MILLION_ATTEMPTS = 8.00

# Data fee, USD per GB of payload delivered. Sized to cover storage
# amplification plus egress at the worst admissible retry rate, with margin.
# At the median 2 KiB payload this adds under $1 per million messages, so small
# payloads barely notice it; 1 MiB payloads pay their own way.
STANDARD_USD_PER_GB = 0.30

FREE = PriceModel(
    name="Free",
    usd_per_million_attempts=0.0,
    usd_per_gb=0.0,
    # QStash's free tier is 1,000/day (~30k/mo). 50k is a deliberate 66% over
    # the reference point: the free tier is a positioning lever, and check 3
    # proves the worst-case cost of it is a couple of dollars.
    included_attempts=50_000,
    retention=Retention(payload_days=1, history_days=3, dlq_days=3),
    hard_cap_attempts=50_000,  # 429 past this: no surprise bill, no unbounded cost
)

# The whole paid offer: $8 per million delivery attempts plus $0.30 per GB
# delivered past the first free GB, with the first 50k attempts free. There
# is no base fee and nothing to pick or negotiate. Retention is one policy
# for everyone paid: long history is cheap (metadata), long payload retention
# is not, and dead jobs keep their payload for the full 30-day DLQ window so
# they stay replayable.
#
# The 1 GB data allowance makes the data fee invisible to ~71% of paying
# tenants on the simulated population, at a cost of ~$132/mo out of ~$7,200
# MRR. Billing policy that lives outside the math: balances accrue until they
# reach $2 before a card is charged, and attempts that fail because of our own
# infrastructure are not billed. README section 7a has the numbers behind $2;
# unlike the rest of the model they are not yet checked by simulate.py.
METERED = PriceModel(
    name="Metered",
    usd_per_million_attempts=METERED_USD_PER_MILLION_ATTEMPTS,
    usd_per_gb=STANDARD_USD_PER_GB,
    included_attempts=50_000,
    retention=Retention(payload_days=3, history_days=14, dlq_days=30),
    included_gb=1.0,
)

LADDER: tuple[PriceModel, ...] = (FREE, METERED)

# Rejected candidates. Kept so the checks in simulate.py have something to
# falsify, rather than the conclusion being asserted in prose.
FLAT_PER_MESSAGE = PriceModel(
    name="Rejected: flat per-message",
    usd_per_million_attempts=8.00,
    usd_per_gb=0.0,
    included_attempts=50_000,
    retention=Retention(payload_days=3, history_days=7, dlq_days=14),
)

CHUNKED = PriceModel(
    name="Rejected: 16 KiB chunked",
    usd_per_million_attempts=8.00,
    usd_per_gb=0.0,
    included_attempts=50_000,
    retention=Retention(payload_days=3, history_days=30, dlq_days=90),
    chunk_bytes=CHUNK_BYTES,
)


def cheapest_plan_for(
    messages: float,
    payload_bytes: float,
    attempts: float,
    ladder: tuple[PriceModel, ...] = LADDER,
) -> tuple[PriceModel, float]:
    """Customers self-select the cheapest plan that serves them. A ladder is
    only sound if it is sound under that behaviour, so the simulation always
    picks the minimum-cost admissible plan rather than an assigned one."""
    options = [
        (p, p.revenue(messages, payload_bytes, attempts))
        for p in ladder
        if p.fits(messages, attempts)
    ]
    return min(options, key=lambda pr: pr[1])
