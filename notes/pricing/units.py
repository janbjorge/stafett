# /// script
# requires-python = ">=3.14"
# dependencies = []
# ///
"""Sourced unit costs and competitor price points.

Every constant here is either (a) a published vendor price with a source URL and
retrieval date, or (b) an explicitly labelled ASSUMPTION. Nothing is guessed
silently. Re-verify prices before quoting them publicly; vendor pricing moves.

Retrieved 2026-08-08.
"""

from __future__ import annotations

from dataclasses import dataclass

# --------------------------------------------------------------------------
# Byte units. Binary, matching ADR 0011.
# --------------------------------------------------------------------------
KIB = 1024
MIB = 1024 * KIB
GIB = 1024 * MIB
GB_DECIMAL = 1_000_000_000  # vendors bill storage/egress in decimal GB

SECONDS_PER_MONTH = 30 * 24 * 3600

# Product limit from ADR 0011: payload is capped at 1 MiB compact JSON.
MAX_PAYLOAD_BYTES = 1 * MIB

# --------------------------------------------------------------------------
# Fly.io Managed Postgres plans.
# Source: https://fly.io/docs/mpg/  (retrieved 2026-08-08)
# All plans include HA, backups, and connection pooling.
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class PgPlan:
    name: str
    usd_per_month: float
    vcpu_class: str
    ram_gb: int
    # ASSUMPTION: sustained write transactions/sec this plan can hold with
    # autovacuum keeping up. Not vendor-published. See model.py::TPS_NOTE.
    assumed_write_tps: int


MPG_PLANS: tuple[PgPlan, ...] = (
    PgPlan("basic", 38.00, "shared-2x", 1, assumed_write_tps=300),
    PgPlan("starter", 72.00, "shared-2x", 2, assumed_write_tps=400),
    PgPlan("launch", 282.00, "performance-2x", 8, assumed_write_tps=2_000),
    PgPlan("scale", 962.00, "performance-4x", 32, assumed_write_tps=5_000),
    PgPlan("performance", 1_922.00, "performance-8x", 64, assumed_write_tps=10_000),
)

# Source: https://fly.io/docs/mpg/ ("$0.28 per provisioned GB for a 30-day month")
MPG_STORAGE_USD_PER_GB_MONTH = 0.28

# --------------------------------------------------------------------------
# Self-managed Postgres on plain Fly Machines, for comparison only.
#
# Fly charges a large premium for the managed product: MPG "launch" is
# performance-2x with 8 GB at $282/mo, while a shared-cpu-4x machine with the
# same 8 GB is $44.44. Not like-for-like (performance vCPUs are dedicated, and
# MPG bundles HA, backups, and pooling), but the gap is far larger than the
# hardware difference. This lineup exists so the model can price the option.
#
# Running this means owning failover, PITR, and version upgrades ourselves,
# which is exactly the ops burden shared tenancy is meant to reduce. This is a
# cost-reduction lever to evaluate someday, not the recommended default.
# --------------------------------------------------------------------------
SELF_MANAGED_PLANS: tuple[PgPlan, ...] = (
    PgPlan("self-2x-4gb", 22.22, "shared-cpu-2x", 4, assumed_write_tps=600),
    PgPlan("self-4x-8gb", 44.44, "shared-cpu-4x", 8, assumed_write_tps=1_200),
    PgPlan("self-4x-8gb-x4", 177.76, "shared-cpu-4x x4", 32, assumed_write_tps=4_800),
)
# Plain volumes, not MPG storage. Source: https://fly.io/docs/about/pricing/
VOLUME_USD_PER_GB_MONTH = 0.15

# --------------------------------------------------------------------------
# Fly.io Machines (API + delivery worker), Amsterdam region.
# Source: https://fly.io/docs/about/pricing/  (retrieved 2026-08-08)
# --------------------------------------------------------------------------
MACHINE_USD_PER_MONTH = {
    ("shared-cpu-1x", 256): 2.02,
    ("shared-cpu-1x", 512): 3.32,
    ("shared-cpu-1x", 1024): 5.92,
    ("shared-cpu-1x", 2048): 11.11,
    ("shared-cpu-2x", 512): 4.04,
    ("shared-cpu-2x", 1024): 6.64,
    ("shared-cpu-2x", 2048): 11.83,
    ("shared-cpu-2x", 4096): 22.22,
    ("shared-cpu-4x", 1024): 8.08,
    ("shared-cpu-4x", 2048): 13.27,
    ("shared-cpu-4x", 4096): 23.66,
    ("shared-cpu-4x", 8192): 44.44,
}

# Source: https://fly.io/docs/about/pricing/ (North America & Europe egress).
EGRESS_USD_PER_GB = 0.02

# --------------------------------------------------------------------------
# What running this in-house costs a competent team. Stafett is pgqueuer +
# Postgres + a worker, all open, so the ceiling on what anyone will pay is the
# cost of running it themselves. Infra is the smallest self-managed Postgres
# plus one worker machine; the dominant term is engineer time.
# --------------------------------------------------------------------------
INHOUSE_INFRA_USD_PER_MONTH = (
    SELF_MANAGED_PLANS[0].usd_per_month + MACHINE_USD_PER_MONTH[("shared-cpu-2x", 2048)]
)
# ASSUMPTION: ongoing ops burden of a self-hosted delivery queue (monitoring,
# upgrades, the occasional stuck-job incident), and a loaded engineer rate.
# (low, high) bounds; the band between them is the in-house cost band.
INHOUSE_OPS_HOURS_PER_MONTH = (2.0, 4.0)
INHOUSE_ENGINEER_USD_PER_HOUR = (100.0, 150.0)

INHOUSE_USD_PER_MONTH_LOW = (
    INHOUSE_INFRA_USD_PER_MONTH
    + INHOUSE_OPS_HOURS_PER_MONTH[0] * INHOUSE_ENGINEER_USD_PER_HOUR[0]
)
INHOUSE_USD_PER_MONTH_HIGH = (
    INHOUSE_INFRA_USD_PER_MONTH
    + INHOUSE_OPS_HOURS_PER_MONTH[1] * INHOUSE_ENGINEER_USD_PER_HOUR[1]
)

# --------------------------------------------------------------------------
# Competitor price points, normalised to USD per 1M billable messages.
# These are REVENUE anchors, not costs.
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Competitor:
    name: str
    base_usd_per_month: float
    usd_per_million: float
    free_per_month: int
    retries_billed: bool
    note: str
    source: str


COMPETITORS: tuple[Competitor, ...] = (
    Competitor(
        name="QStash pay-as-you-go",
        base_usd_per_month=0.0,
        usd_per_million=10.00,  # $1 per 100K
        free_per_month=30_000,  # 1,000/day
        retries_billed=True,
        note="each delivery attempt counts as one message; 10MB max size",
        source="https://upstash.com/pricing/qstash",
    ),
    Competitor(
        name="QStash Fixed 1M/day",
        base_usd_per_month=180.0,
        usd_per_million=0.0,
        free_per_month=30_000_000,  # 1M/day
        retries_billed=True,
        note="flat tier; 50MB max size, 30d DLQ retention",
        source="https://upstash.com/pricing/qstash",
    ),
    Competitor(
        name="Google Cloud Tasks",
        base_usd_per_month=0.0,
        usd_per_million=0.40,
        free_per_month=1_000_000,
        retries_billed=True,
        note="billed per 32KB chunk; network egress extra",
        source="https://cloud.google.com/tasks/pricing",
    ),
    Competitor(
        name="Hookdeck Team (Event Gateway)",
        base_usd_per_month=39.0,
        usd_per_million=30.00,  # $3.00 per 100K, first tier
        free_per_month=10_000,
        retries_billed=False,
        note="retries included in event price; falls to $3.30/M above 500M",
        source="https://www.hookdeck.com/pricing",
    ),
    Competitor(
        name="Svix Professional",
        base_usd_per_month=490.0,
        usd_per_million=100.00,  # $1 per 10,000 at lower tiers
        free_per_month=50_000,
        retries_billed=False,
        note="retries free; volume discounts at millions/mo",
        source="https://www.svix.com/pricing/",
    ),
)
