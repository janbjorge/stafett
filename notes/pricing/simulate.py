# /// script
# requires-python = ">=3.14"
# dependencies = ["tabulate>=0.9"]
# ///
"""Stafett pricing: cost model, Monte Carlo, and correctness checks.

Run:  uv run notes/pricing/simulate.py

Every number printed is computed here from the sourced constants in units.py;
nothing is claimed in prose that is not derived in code. Exit code is non-zero
if any correctness check fails, so this file is a regression test on the price
model, not just a report. The only dependency is tabulate, declared inline
(PEP 723), so the script stays standalone under plain `uv run`.

Sections:
  1. Cell economics: what a million messages actually costs
  2. Monte Carlo over a heavy-tailed tenant population
  3. In-house crossover: where "just run pgqueuer yourself" wins
  4. Correctness checks (exhaustive grids; these are the "proof")
  5. Sensitivity: does anything flip when the load-bearing assumptions move

The dedicated-Postgres-per-customer analysis (ADR 0004's paid tier, refuted)
is recorded in notes/dedicated-pg-scaling.md (at commit a576927) and the README; the code that
produced it lives on as model.dedicated_cogs_per_tenant.
"""

from __future__ import annotations

import random
import statistics
import sys
from dataclasses import replace
from pathlib import Path

from tabulate import tabulate

sys.path.insert(0, str(Path(__file__).parent))

import model as m  # noqa: E402
import units as u  # noqa: E402
from model import (  # noqa: E402
    CHUNKED,
    FLAT_PER_MESSAGE,
    FREE,
    LADDER,
    METERED,
    OPTIMISED_RESOURCES,
    Retention,
    cell_capacity_messages_per_month,
    cheapest_plan_for,
    fleet_cogs,
    gb_months_per_message,
    marginal_cost_per_message,
    worst_cell_usd_per_million,
)
from units import (  # noqa: E402
    COMPETITORS,
    GB_DECIMAL,
    INHOUSE_INFRA_USD_PER_MONTH,
    INHOUSE_USD_PER_MONTH_HIGH,
    INHOUSE_USD_PER_MONTH_LOW,
    KIB,
    MAX_PAYLOAD_BYTES,
    MPG_PLANS,
)

SEED = 20260808  # fixed: this file produces the same numbers on every run

# The "typical" tenant, used where a single figure is needed. The Monte Carlo
# does not use these; it samples distributions.
TYPICAL_PAYLOAD_BYTES = 2 * KIB
TYPICAL_ATTEMPTS = 1.15  # mean delivery attempts per delivered message
TYPICAL_RETENTION = METERED.retention

FAILURES: list[str] = []


def hr(title: str) -> None:
    print(f"\n{'=' * 78}\n{title}\n{'=' * 78}")


def check(passed: bool, label: str) -> bool:
    if not passed:
        FAILURES.append(label)
    return passed


def show(rows: list, headers: list[str]) -> None:
    print(tabulate(rows, headers=headers, tablefmt="simple", disable_numparse=True))


# ---------------------------------------------------------------------------
# 1. Cell economics
# ---------------------------------------------------------------------------


def section_cell_economics() -> None:
    hr("1. CELL ECONOMICS: COST PER MILLION DELIVERED MESSAGES")
    print("Throughput capacity and amortised database cost, at 100% cell fill:\n")
    show(
        [
            (
                plan.name,
                f"{plan.usd_per_month:,.2f}",
                f"{cell_capacity_messages_per_month(plan):,.0f}",
                f"{plan.usd_per_month / cell_capacity_messages_per_month(plan) * 1e6:.2f}",
            )
            for plan in MPG_PLANS
        ],
        ["plan", "$/mo", "msgs/mo capacity", "$/M msgs (db only)"],
    )
    print(
        "\nBigger plans do not buy cheaper throughput on Fly MPG: $/M is roughly flat\n"
        "across the lineup. Scaling a cell UP does not improve unit economics.\n"
        "Only cell FILL does, which is the whole argument for shared tenancy."
    )

    print("\nFull COGS at fleet scale (2 KiB payloads, Metered retention):\n")
    rows = []
    for msgs in (1_000_000, 10_000_000, 100_000_000, 1_000_000_000):
        c = fleet_cogs(msgs, TYPICAL_PAYLOAD_BYTES, TYPICAL_ATTEMPTS, TYPICAL_RETENTION)
        bound = c.sizing.bound_by if c.sizing else "?"
        if c.sizing and c.sizing.exceeds_ops_budget:
            bound += " (EXCEEDS OPS BUDGET)"
        rows.append(
            (
                f"{msgs:,}",
                f"{c.database:,.2f}",
                f"{c.storage:,.2f}",
                f"{c.egress:,.2f}",
                f"{c.compute:,.2f}",
                f"{c.total:,.2f}",
                f"{c.usd_per_million:.2f}",
                bound,
            )
        )
    show(
        rows,
        ["msgs/mo", "db", "storage", "egress", "compute", "total", "$/M", "bound by"],
    )

    print("\nWhat retention costs. Same 100M msgs/mo fleet, 2 KiB payloads:\n")
    policies = (
        ("payload 1d / history 3d / dlq 3d  (Free)", FREE.retention),
        ("payload 3d / history 14d / dlq 30d  (Metered)", METERED.retention),
        (
            "payload 7d / history 90d / dlq 90d  (hypothetical add-on)",
            Retention(7, 90, 90),
        ),
        ("payload 90d / history 90d / dlq 90d  (naive)", Retention(90, 90, 90)),
    )
    show(
        [
            (label, f"{c.total:,.2f}", f"{c.usd_per_million:.2f}")
            for label, ret in policies
            for c in (
                fleet_cogs(100_000_000, TYPICAL_PAYLOAD_BYTES, TYPICAL_ATTEMPTS, ret),
            )
        ],
        ["policy", "$/mo", "$/M"],
    )
    print(
        "\nThe naive row is why payload retention is decoupled from history retention.\n"
        "Metadata is cheap to keep for 90 days; payloads are not."
    )

    print("\nCompetitor revenue anchors at a 1M message/month tenant:\n")
    show(
        [
            (
                comp.name,
                f"{comp.base_usd_per_month + max(0, 1_000_000 - comp.free_per_month) / 1e6 * comp.usd_per_million:,.2f}",
                comp.note[:48],
            )
            for comp in COMPETITORS
        ],
        ["competitor", "$/mo", "note"],
    )


# ---------------------------------------------------------------------------
# 2. Monte Carlo
# ---------------------------------------------------------------------------


def sample_tenant(rng: random.Random) -> tuple[float, float, float]:
    """Return (messages/month, mean payload bytes, mean attempts).

    Volume is lognormal: SaaS usage is heavy-tailed, a handful of tenants dwarf
    the rest. Calibrated so the median tenant sends ~30k/mo and roughly 1 in 100
    sends over 4M/mo. Payload is lognormal, clipped at the ADR 0011 1 MiB cap.
    """
    messages = rng.lognormvariate(mu=10.3, sigma=2.1)
    payload = min(MAX_PAYLOAD_BYTES, rng.lognormvariate(mu=7.4, sigma=1.3))
    attempts = 1.0 + rng.betavariate(1.2, 8.0) * 2.5
    return messages, payload, attempts


def section_monte_carlo(n_tenants: int = 2_000) -> None:
    hr(f"2. MONTE CARLO: {n_tenants} TENANTS, HEAVY-TAILED VOLUME")
    rng = random.Random(SEED)
    tenants = [sample_tenant(rng) for _ in range(n_tenants)]

    vols = sorted(t[0] for t in tenants)
    pays = sorted(t[1] for t in tenants)
    print("Sampled population:\n")
    show(
        [
            (
                label,
                f"{q[49]:,.0f}",
                f"{q[89]:,.0f}",
                f"{q[98]:,.0f}",
                f"{data[-1]:,.0f}",
            )
            for label, data in (("messages/mo", vols), ("payload bytes", pays))
            for q in (statistics.quantiles(data, n=100),)
        ],
        ["", "p50", "p90", "p99", "max"],
    )
    total_msgs = sum(vols)
    print(f"\n  fleet total: {total_msgs:,.0f} messages/month")
    print(
        f"  top 1% of tenants generate "
        f"{sum(vols[-(n_tenants // 100) :]) / total_msgs:.1%} of all traffic"
    )

    revenue = 0.0
    plan_counts: dict[str, int] = {}
    plan_revenue: dict[str, float] = {}
    weighted = {
        "retention_history": 0.0,
        "retention_payload": 0.0,
        "retention_dlq": 0.0,
        "payload": 0.0,
        "attempts": 0.0,
    }

    for msgs, payload, attempts in tenants:
        plan, price = cheapest_plan_for(msgs, payload, attempts)
        revenue += price
        plan_counts[plan.name] = plan_counts.get(plan.name, 0) + 1
        plan_revenue[plan.name] = plan_revenue.get(plan.name, 0.0) + price
        weighted["retention_history"] += msgs * plan.retention.history_days
        weighted["retention_payload"] += msgs * plan.retention.payload_days
        weighted["retention_dlq"] += msgs * plan.retention.dlq_days
        weighted["payload"] += msgs * payload
        weighted["attempts"] += msgs * attempts

    mean_retention = Retention(
        payload_days=weighted["retention_payload"] / total_msgs,
        history_days=weighted["retention_history"] / total_msgs,
        dlq_days=weighted["retention_dlq"] / total_msgs,
    )
    mean_payload = weighted["payload"] / total_msgs
    mean_attempts = weighted["attempts"] / total_msgs
    cogs = fleet_cogs(total_msgs, mean_payload, mean_attempts, mean_retention)

    print("\nPlan mix under self-selection (each tenant picks its cheapest plan):\n")
    show(
        [
            (
                plan.name,
                plan_counts.get(plan.name, 0),
                f"{plan_revenue.get(plan.name, 0.0):,.2f}",
                f"{(plan_revenue.get(plan.name, 0.0) / revenue if revenue else 0):.1%}",
                f"{(plan_revenue.get(plan.name, 0.0) / plan_counts[plan.name] if plan_counts.get(plan.name) else 0):,.2f}",
            )
            for plan in LADDER
        ],
        ["plan", "tenants", "revenue $/mo", "% of rev", "ARPU $"],
    )

    print(
        f"\nTraffic-weighted means: payload={mean_payload:,.0f} B, "
        f"attempts={mean_attempts:.2f}, history={mean_retention.history_days:.1f} d"
    )
    print(f"\n{'MRR':>22}: ${revenue:>12,.2f}")
    print(
        f"{'COGS':>22}: ${cogs.total:>12,.2f}   (db {cogs.database:,.0f} / "
        f"storage {cogs.storage:,.0f} / egress {cogs.egress:,.0f} / "
        f"compute {cogs.compute:,.0f})"
    )
    margin = (revenue - cogs.total) / revenue
    print(f"{'gross margin':>22}: {margin:>12.1%}")
    print(f"{'COGS $/M messages':>22}: ${cogs.usd_per_million:>12.2f}")
    print(f"{'blended price $/M':>22}: ${revenue / total_msgs * 1e6:>12.2f}")
    print(
        f"{'free-tier tenants':>22}: {plan_counts.get(FREE.name, 0):>12,} "
        f"({plan_counts.get(FREE.name, 0) / n_tenants:.0%})"
    )

    # Same population, same prices, on the optimised write path. Pricing cannot
    # fix a cost problem; engineering can. Splitting the two assertions keeps
    # that distinction visible instead of tuning the price until a round number
    # is hit.
    cogs_opt = fleet_cogs(
        total_msgs, mean_payload, mean_attempts, mean_retention, OPTIMISED_RESOURCES
    )
    margin_opt = (revenue - cogs_opt.total) / revenue
    today_w = m.DEFAULT_RESOURCES.writes_per_message
    opt_w = OPTIMISED_RESOURCES.writes_per_message
    print(f"\n{f'margin, write path = {today_w}':>26}: {margin:>8.1%}  (today)")
    print(
        f"{f'margin, write path = {opt_w}':>26}: {margin_opt:>8.1%}  "
        f"(batched attempt insert, conditional NOTIFY)"
    )

    if check(margin > 0.40, "current write path is gross-margin viable (>40%)"):
        print("  -> PASS: viable today at these prices, but not comfortable.")
    else:
        print(f"  -> FAIL: {margin:.1%} does not fund a business.")
    if check(margin_opt >= 0.60, "optimised write path reaches 60% at the same prices"):
        print("  -> PASS: 60%+ is reachable without raising prices. The gap between")
        print("     these two rows is an engineering task, not a pricing decision.")
    else:
        print(
            f"  -> FAIL: even at 5 writes/message the model only reaches {margin_opt:.1%};"
        )
        print("     the prices, not the write path, are the problem.")


# ---------------------------------------------------------------------------
# 3. In-house crossover
# ---------------------------------------------------------------------------


def section_inhouse_crossover() -> None:
    hr("3. IN-HOUSE CROSSOVER: WHERE SELF-HOSTING WINS, AND WHY THAT IS FINE")
    print(
        "Stafett is pgqueuer + Postgres + a worker, all open. The ceiling on what\n"
        "anyone will pay is the cost of running it themselves:\n"
        f"${INHOUSE_INFRA_USD_PER_MONTH:.0f}/mo of infra plus ops time, i.e. "
        f"${INHOUSE_USD_PER_MONTH_LOW:.0f}-{INHOUSE_USD_PER_MONTH_HIGH:.0f}/mo all-in "
        "(assumptions in units.py).\n"
        "This is why there are no volume brackets: customers big enough to earn a\n"
        "discount are exactly the ones for whom self-hosting is rational, so the\n"
        "price targets the teams below the crossover instead.\n"
    )
    rows = []
    for vol in (1e6, 5e6, 10e6, 30e6, 50e6, 100e6):
        price = METERED.revenue(vol, TYPICAL_PAYLOAD_BYTES, TYPICAL_ATTEMPTS)
        if price < INHOUSE_USD_PER_MONTH_LOW:
            pos = "below band: we win"
        elif price <= INHOUSE_USD_PER_MONTH_HIGH:
            pos = "inside band: contested"
        else:
            pos = "above band: in-house wins"
        rows.append((f"{vol:,.0f}", f"{price:,.2f}", pos))
    show(rows, ["msgs/mo", "metered $/mo", "position"])

    target_price = METERED.revenue(10_000_000, TYPICAL_PAYLOAD_BYTES, TYPICAL_ATTEMPTS)
    print(
        f"\n  Target-segment ceiling: 10M msgs/mo bills ${target_price:.2f}/mo, against"
    )
    print(
        f"  the cheapest credible in-house cost of ${INHOUSE_USD_PER_MONTH_LOW:.0f}/mo."
    )
    if check(
        target_price < INHOUSE_USD_PER_MONTH_LOW,
        "cheaper than the cheapest in-house estimate up to 10M msgs/mo",
    ):
        print(
            "  -> PASS: everyone in the target segment saves money by not self-hosting."
        )
    else:
        print("  -> FAIL: part of the target segment is better off self-hosting.")


# ---------------------------------------------------------------------------
# 4. Correctness checks
# ---------------------------------------------------------------------------


def section_correctness() -> None:
    hr("4. CORRECTNESS CHECKS")
    db_rate = worst_cell_usd_per_million()
    db_rate_underfilled = worst_cell_usd_per_million(min_fill=0.5)
    print(
        "Database rate at full cells (applies at fleet scale): "
        f"${db_rate:.2f}/M messages"
    )
    print(
        f"Database rate at half-empty cells (small fleet, early days): "
        f"${db_rate_underfilled:.2f}/M messages\n"
    )

    payload_grid = [1] + [i * KIB for i in range(1, 1025)]  # 1 B .. 1 MiB
    attempt_grid = [1.0, 1.5, 2.0, 3.0, 5.0]

    def sweep(plan) -> tuple[int, int, tuple[float, str, int, float]]:
        """Return (combinations checked, violations, tightest margin)."""
        checked = 0
        violations = 0
        tightest = (float("inf"), plan.name, 0, 0.0)
        for payload in payload_grid:
            for attempts in attempt_grid:
                cost = marginal_cost_per_message(
                    payload, attempts, plan.retention, db_usd_per_million=db_rate
                )
                price = plan.price_per_message(payload, attempts)
                checked += 1
                if price <= cost:
                    violations += 1
                if price - cost < tightest[0]:
                    tightest = (price - cost, plan.name, payload, attempts)
        return checked, violations, tightest

    # --- Check 1 -----------------------------------------------------------
    print("Check 1: rejected candidates really are unsound (not rejected in prose).")
    for rejected in (FLAT_PER_MESSAGE, CHUNKED):
        _, violations, tightest = sweep(rejected)
        deficit, _, payload, att = tightest
        print(f"  {rejected.name}: {violations:,} loss-making combinations")
        print(
            f"    worst witness: payload={payload:,} B, attempts={att}, "
            f"deficit ${-deficit * 1e6:,.2f}/M"
        )
        check(violations > 0, f"{rejected.name} shown unsound")
    print("  -> CONFIRMED: a single per-message price cannot track a cost that has")
    print("     both a fixed per-message term and a per-byte term.")

    # --- Check 2 -----------------------------------------------------------
    print(
        "\nCheck 2: the two-part tariff is profitable across the whole admissible space."
    )
    print(
        "  Exhaustive sweep, not a spot check: every payload size and attempt rate on"
    )
    print(
        "  the Metered plan. Marginal cost includes the storage-forced-cell surcharge,"
    )
    print("  so storage-bound shapes (big payloads, long DLQ) are priced honestly.")
    total_checked = 0
    total_violations = 0
    overall_tightest = (float("inf"), "", 0, 0.0)
    for plan in (METERED,):
        checked, violations, tightest = sweep(plan)
        total_checked += checked
        total_violations += violations
        overall_tightest = min(overall_tightest, tightest, key=lambda t: t[0])
    print(f"  swept {total_checked:,} combinations")
    d, name, payload, att = overall_tightest
    if check(total_violations == 0, "two-part tariff profitable everywhere"):
        print(
            f"  -> PASS. Tightest margin ${d * 1e6:,.2f}/M at "
            f"{name}, payload={payload:,} B, attempts={att}"
        )
    else:
        print(
            f"  -> FAIL: {total_violations:,} loss-making combinations. Worst: {name}, "
            f"payload={payload:,} B, attempts={att}, deficit ${-d * 1e6:,.2f}/M"
        )

    # --- Check 3 -----------------------------------------------------------
    print("\nCheck 3: a single free tenant's worst-case cost is bounded.")
    cap = FREE.hard_cap_attempts or 0
    free_worst = (cap / 5.0) * marginal_cost_per_message(
        MAX_PAYLOAD_BYTES, 5.0, FREE.retention, db_usd_per_million=db_rate
    )
    print(
        f"  hard cap {cap:,.0f} delivery attempts/month, enforced with 429 rather than"
    )
    print("  overage, so a free tenant can never generate an unbounded bill or an")
    print("  unbounded cost. Worst case is every attempt carrying a 1 MiB payload:")
    print(f"  {cap / 5:,.0f} messages x 5 attempts x 1 MiB = ${free_worst:,.2f}/mo")
    if check(free_worst <= 25.0, "free tier cost bounded"):
        print(
            "  -> PASS: an abusive free tenant costs less than one paying tenant earns."
        )
    else:
        print("  -> FAIL: the free tier is unbounded enough to be farmed.")

    # --- Check 4 -----------------------------------------------------------
    print("\nCheck 4: effective price is monotonic in volume (no billing cliffs).")
    inversions = []
    prev_price = -1.0
    vol = 1_000.0
    while vol <= 1_000_000_000:
        _, price = cheapest_plan_for(vol, TYPICAL_PAYLOAD_BYTES, TYPICAL_ATTEMPTS)
        if price < prev_price - 1e-9:
            inversions.append((vol, prev_price, price))
        prev_price = price
        vol *= 1.02
    if check(not inversions, "no billing cliffs"):
        print("  -> PASS: swept 1k..1B messages at 2% steps; price never decreases.")
    else:
        print(
            f"  -> FAIL: {len(inversions)} volumes where sending MORE costs LESS. "
            f"First at {inversions[0][0]:,.0f} msgs."
        )

    # Monotonicity in payload size and attempts needs no check anymore:
    # Metered revenue is linear in both (one rate, one data fee, no brackets),
    # so it holds by construction. The volume check above still matters because
    # tenants can cross the Free -> Metered boundary.

    # --- Check 5 -----------------------------------------------------------
    print("\nCheck 5: positioning. Undercut QStash pay-as-you-go at every volume.")
    qstash = next(c for c in COMPETITORS if c.name == "QStash pay-as-you-go")
    lost = 0
    rows = []
    for vol in (10_000, 30_000, 100_000, 1_000_000, 10_000_000, 100_000_000):
        plan, ours = cheapest_plan_for(vol, TYPICAL_PAYLOAD_BYTES, TYPICAL_ATTEMPTS)
        theirs = (
            qstash.base_usd_per_month
            + max(0.0, vol * TYPICAL_ATTEMPTS - qstash.free_per_month)
            / 1e6
            * qstash.usd_per_million
        )
        if ours > theirs + 1e-9:
            lost += 1
        saving = (theirs - ours) / theirs if theirs else 0.0
        flag = "" if ours <= theirs + 1e-9 else "  <-- LOSES"
        rows.append(
            (
                f"{vol:,}",
                plan.name,
                f"{ours:,.2f}",
                f"{theirs:,.2f}",
                f"{saving:.0%}{flag}",
            )
        )
    show(rows, ["msgs/mo", "plan", "stafett $", "qstash $", "saving"])
    if check(lost == 0, "undercuts QStash at every tested volume"):
        print("  -> PASS.")
    else:
        print(f"  -> FAIL: more expensive than QStash at {lost} of the tested volumes.")

    # --- Check 6 -----------------------------------------------------------
    print(
        "\nCheck 6: the metered rate still clears COGS at the largest servable fleet."
    )
    floor_rate = METERED.usd_per_million_attempts
    # Largest fleet the 8-cell ops budget can carry, at today's write path.
    # The binding constraint is whichever runs out first: cell throughput, or
    # cell storage at the Metered retention policy. Using throughput alone
    # overstates the ceiling ~2.3x and silently violates MAX_CELLS.
    throughput_ceiling = m.MAX_CELLS * max(
        cell_capacity_messages_per_month(p) for p in MPG_PLANS
    )
    storage_ceiling = (m.MAX_CELLS * m.MAX_GB_PER_CELL) / gb_months_per_message(
        TYPICAL_PAYLOAD_BYTES, TYPICAL_ATTEMPTS, METERED.retention
    )
    ceiling = min(throughput_ceiling, storage_ceiling)
    bound = "storage" if storage_ceiling < throughput_ceiling else "throughput"
    big = fleet_cogs(
        ceiling, TYPICAL_PAYLOAD_BYTES, TYPICAL_ATTEMPTS, METERED.retention
    )
    assert big.sizing is not None
    servable = big.sizing.cells <= m.MAX_CELLS and not big.sizing.exceeds_ops_budget
    check(servable, "ceiling fleet actually fits inside the cell ops budget")
    print(
        f"  the {m.MAX_CELLS}-cell ops budget caps the fleet at {ceiling:,.0f} msgs/mo "
        f"({bound}-bound)"
    )
    print(
        f"  sized at {big.sizing.cells} x {big.sizing.plan.name} "
        f"({'fits' if servable else 'DOES NOT FIT'} the ops budget)"
    )
    print(
        f"  metered rate ${floor_rate:.2f}/M vs COGS ${big.usd_per_million:.2f}/M "
        f"at that ceiling"
    )
    if check(
        floor_rate > big.usd_per_million, "metered rate above COGS at the ceiling"
    ):
        print(
            f"  -> PASS: margin at the ceiling is "
            f"{(floor_rate - big.usd_per_million) / floor_rate:.0%}."
        )
    else:
        print("  -> FAIL: the largest customers are served at a loss.")
    print(f"  NOTE: growing past {ceiling / 1e6:,.0f}M msgs/mo needs the write-path")
    print(
        "  optimisation (section 5b), not more cells. Reaching that scale requires it."
    )

    # --- Check 7 -----------------------------------------------------------
    print("\nCheck 7: the single rate absorbs the underfill penalty of early days.")
    print("  Small fleets run half-empty cells, and with one rate there is no top")
    print("  bracket to hide that in: the same $8/M has to cover it.")
    underfilled_cost = (
        marginal_cost_per_message(
            TYPICAL_PAYLOAD_BYTES,
            TYPICAL_ATTEMPTS,
            METERED.retention,
            db_usd_per_million=db_rate_underfilled,
        )
        * 1e6
    )
    rate_price = (
        METERED.price_per_message(TYPICAL_PAYLOAD_BYTES, TYPICAL_ATTEMPTS) * 1e6
    )
    print(
        f"  ${rate_price:.2f}/M with data fee, vs ${underfilled_cost:.2f}/M cost "
        f"at half-empty cells"
    )
    if check(rate_price > underfilled_cost, "single rate covers underfilled cells"):
        print(
            f"  -> PASS: margin {(rate_price - underfilled_cost) / rate_price:.0%} "
            f"even with cells half empty."
        )
    else:
        print("  -> FAIL: early-stage fleets lose money on every message.")

    # --- Check 8 -----------------------------------------------------------
    print("\nCheck 8: the 1 GB data allowance cannot be abused into a real cost.")
    print("  The data fee is waived below 1 GB delivered/month. Worst case is a")
    print("  tenant shaping traffic to fill exactly that allowance with max-size")
    print("  payloads; the allowance then costs us at most:")
    waiver_msgs = METERED.included_gb * GB_DECIMAL / MAX_PAYLOAD_BYTES
    waiver_cost = waiver_msgs * marginal_cost_per_message(
        MAX_PAYLOAD_BYTES, 1.0, METERED.retention, db_usd_per_million=db_rate
    )
    print(
        f"  {waiver_msgs:,.0f} messages x 1 MiB = ${waiver_cost:.2f}/mo per tenant, "
        f"and those attempts still bill at the rate."
    )
    if check(waiver_cost <= 0.25, "data-fee allowance cost bounded per tenant"):
        print("  -> PASS: the allowance is marketing that costs cents.")
    else:
        print("  -> FAIL: the allowance is large enough to matter; shrink it.")


# ---------------------------------------------------------------------------
# 5. Sensitivity
# ---------------------------------------------------------------------------


def section_sensitivity() -> None:
    hr("5. SENSITIVITY TO THE LOAD-BEARING ASSUMPTIONS")
    floor_rate = METERED.usd_per_million_attempts

    print("5a. Postgres sustained write TPS. Not vendor-published and not yet")
    print(
        "    benchmarked, so it is swept 10x in each direction. Fleet: 100M msgs/mo.\n"
    )
    rows = []
    original = u.MPG_PLANS
    try:
        for mult in (0.1, 0.25, 0.5, 1.0, 2.0, 4.0, 10.0):
            plans = tuple(
                replace(p, assumed_write_tps=max(1, int(p.assumed_write_tps * mult)))
                for p in original
            )
            u.MPG_PLANS = m.MPG_PLANS = plans
            c = fleet_cogs(
                100_000_000, TYPICAL_PAYLOAD_BYTES, TYPICAL_ATTEMPTS, METERED.retention
            )
            rows.append(
                (
                    f"{mult:.2f}x",
                    f"{c.total:,.2f}",
                    f"{c.usd_per_million:.2f}",
                    f"{(floor_rate - c.usd_per_million) / floor_rate:.1%}",
                )
            )
    finally:
        u.MPG_PLANS = m.MPG_PLANS = original
    show(rows, ["tps mult", "COGS $/mo", "$/M", "margin @ rate"])

    print("\n5b. Writes per delivered message. 8 today; 5 is reachable by batching the")
    print("    attempt insert with the status update and skipping NOTIFY when no")
    print("    dashboard is subscribed.\n")
    rows = []
    for w in (12, 10, 8, 6, 5, 4):
        res = replace(m.DEFAULT_RESOURCES, writes_per_message=w)
        c = fleet_cogs(
            100_000_000, TYPICAL_PAYLOAD_BYTES, TYPICAL_ATTEMPTS, METERED.retention, res
        )
        marker = (
            "<- today"
            if w == m.DEFAULT_RESOURCES.writes_per_message
            else ("<- optimised" if w == OPTIMISED_RESOURCES.writes_per_message else "")
        )
        rows.append(
            (
                w,
                f"{c.total:,.2f}",
                f"{c.usd_per_million:.2f}",
                f"{(floor_rate - c.usd_per_million) / floor_rate:.1%}",
                marker,
            )
        )
    show(rows, ["writes/msg", "COGS $/mo", "$/M", "margin @ rate", ""])

    print("\n5c. Mean payload size. Drives storage and egress, not throughput.\n")
    rows = []
    for payload in (256, 1 * KIB, 2 * KIB, 8 * KIB, 64 * KIB, 256 * KIB):
        c = fleet_cogs(100_000_000, payload, TYPICAL_ATTEMPTS, METERED.retention)
        # Bigger payloads pay the data fee, so compare against the two-part price.
        price = METERED.price_per_message(payload, TYPICAL_ATTEMPTS) * 1e6
        rows.append(
            (
                f"{payload:,}",
                f"{c.total:,.2f}",
                f"{c.usd_per_million:.2f}",
                f"{(price - c.usd_per_million) / price:.1%}",
            )
        )
    show(rows, ["payload B", "COGS $/mo", "$/M", "margin @ price"])
    print("\n    Margin holds as payloads grow only because of the per-GB data fee.")
    print("    Under a single per-message price this column goes negative (check 1).")


def main() -> int:
    section_cell_economics()
    section_monte_carlo()
    section_inhouse_crossover()
    section_correctness()
    section_sensitivity()
    hr("RESULT")
    if FAILURES:
        print(
            f"{len(FAILURES)} CHECK(S) FAILED. The price model is not sound as written:"
        )
        for f in FAILURES:
            print(f"  - {f}")
        return 1
    print("ALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
