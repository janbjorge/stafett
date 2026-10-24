"""Billing state and the usage meter against real Postgres (ADR 0002)."""

from __future__ import annotations

import asyncio
from datetime import date

from stafett.adapters.persistence import PgBillingRepository, open_pool
from stafett.domain.billing import BillingStatus, Entitlement, Plan
from stafett.domain.jobs.models import TenantId

AUGUST = date(2026, 8, 1)
SEPTEMBER = date(2026, 9, 1)


async def test_a_tenant_with_no_rows_reads_as_the_free_plan(dsn: str) -> None:
    """Nothing writes a billing row before the first enqueue is judged."""
    async with open_pool(dsn, max_size=2) as pool:
        state = await PgBillingRepository(pool).state(TenantId("fresh"), AUGUST)

    assert state.plan is Plan.free
    assert state.status is BillingStatus.ok
    assert state.balance_cents == 0
    assert state.usage.attempts == 0
    assert state.usage.delivered_bytes == 0


async def test_the_meter_accumulates_per_tenant_and_period(dsn: str) -> None:
    tenant = TenantId("metered")
    other = TenantId("neighbour")

    async with open_pool(dsn, max_size=4) as pool:
        billing = PgBillingRepository(pool)

        await billing.record_attempt(tenant, AUGUST, delivered_bytes=1_000)
        await billing.record_attempt(tenant, AUGUST, delivered_bytes=2_048)
        await billing.record_attempt(tenant, SEPTEMBER, delivered_bytes=9_000)
        await billing.record_attempt(other, AUGUST, delivered_bytes=7_000)

        august = await billing.state(tenant, AUGUST)
        september = await billing.state(tenant, SEPTEMBER)
        neighbour = await billing.state(other, AUGUST)

    assert august.usage.attempts == 2
    assert august.usage.delivered_bytes == 3_048
    # A new month starts from zero, which is what makes the free cap reset.
    assert september.usage.attempts == 1
    assert september.usage.delivered_bytes == 9_000
    assert neighbour.usage.attempts == 1


async def test_concurrent_attempts_do_not_lose_counts(dsn: str) -> None:
    """Workers meter the same tenant at once; the upsert adds under the lock."""
    tenant = TenantId("busy")

    async with open_pool(dsn, max_size=8) as pool:
        billing = PgBillingRepository(pool)
        await asyncio.gather(
            *(
                billing.record_attempt(tenant, AUGUST, delivered_bytes=100)
                for _ in range(50)
            )
        )
        state = await billing.state(tenant, AUGUST)

    assert state.usage.attempts == 50
    assert state.usage.delivered_bytes == 5_000


async def test_plan_and_balance_come_from_the_billing_row(dsn: str) -> None:
    tenant = TenantId("customer")

    async with open_pool(dsn, max_size=2) as pool:
        async with pool.acquire() as connection:
            await connection.execute(
                """
                INSERT INTO stafett_tenant_billing (
                    tenant_id, plan, billing_status, balance_cents, created_at
                )
                VALUES ($1, 'metered', 'past_due', 250, now())
                """,
                str(tenant),
            )
        # Counters and plan live in different tables, so the read has to find
        # both -- or neither, when only one of them exists.
        await PgBillingRepository(pool).record_attempt(
            tenant, AUGUST, delivered_bytes=4_096
        )
        state = await PgBillingRepository(pool).state(tenant, AUGUST)

    assert state.plan is Plan.metered
    assert state.status is BillingStatus.past_due
    assert state.balance_cents == 250
    assert state.usage.attempts == 1
    assert state.usage.delivered_bytes == 4_096


async def test_apply_entitlement_upserts_plan_and_opaque_provider_ids(
    dsn: str,
) -> None:
    tenant = TenantId("customer")

    async with open_pool(dsn, max_size=2) as pool:
        billing = PgBillingRepository(pool)
        await billing.apply_entitlement(
            Entitlement(
                tenant_id=tenant,
                plan=Plan.metered,
                status=BillingStatus.ok,
                provider_customer_id="cus_example",
                provider_subscription_id="sub_example",
            )
        )
        await billing.apply_entitlement(
            Entitlement(
                tenant_id=tenant,
                plan=Plan.metered,
                status=BillingStatus.past_due,
                provider_customer_id="cus_example",
                provider_subscription_id="sub_example",
            )
        )
        state = await billing.state(tenant, AUGUST)

    assert state.plan is Plan.metered
    assert state.status is BillingStatus.past_due
    assert state.provider_customer_id == "cus_example"
    assert state.provider_subscription_id == "sub_example"
    assert state.balance_cents == 0
