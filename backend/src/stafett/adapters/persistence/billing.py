"""Billing state and the month-to-date usage meter (ADR 0039).

Two tables, both keyed so every access is a primary-key lookup: the enqueue
gate reads on each request and the delivery worker writes on each attempt, so
neither may turn into a scan.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import date
from typing import Protocol

import asyncpg

from stafett.domain.billing import (
    BillingPort,
    BillingState,
    BillingStatus,
    Entitlement,
    Plan,
    UsageTotals,
    billing_period,
)
from stafett.domain.jobs.models import TenantId


class SupportsBillingSql(Protocol):
    async def execute(self, query: str, *args: object) -> object: ...

    async def fetchrow(self, query: str, *args: object) -> asyncpg.Record | None: ...


@dataclass(frozen=True, slots=True)
class BillingQueries:
    connection: SupportsBillingSql

    async def state(self, tenant_id: TenantId, period: date) -> BillingState:
        """Plan, status, balance, and this period's counters in one round trip.

        Both joins are primary-key lookups against a one-row scalar source, and
        a tenant with no rows in either table reads as the free-plan defaults —
        which is what a tenant that has only ever been issued a token is.
        """
        row = await self.connection.fetchrow(
            """
            SELECT
                coalesce(b.plan, 'free') AS plan,
                coalesce(b.billing_status, 'ok') AS billing_status,
                coalesce(b.balance_cents, 0) AS balance_cents,
                b.provider_customer_id,
                b.provider_subscription_id,
                coalesce(u.attempts, 0) AS attempts,
                coalesce(u.delivered_bytes, 0) AS delivered_bytes
            FROM (SELECT $1::text AS tenant_id) AS t
            LEFT JOIN stafett_tenant_billing b ON b.tenant_id = t.tenant_id
            LEFT JOIN stafett_tenant_usage u
                ON u.tenant_id = t.tenant_id AND u.period = $2
            """,
            str(tenant_id),
            period,
        )
        if row is None:  # pragma: no cover - the scalar source always has a row
            return BillingState()
        return BillingState(
            plan=Plan(row["plan"]),
            status=BillingStatus(row["billing_status"]),
            balance_cents=row["balance_cents"],
            provider_customer_id=row["provider_customer_id"],
            provider_subscription_id=row["provider_subscription_id"],
            usage=UsageTotals(
                attempts=row["attempts"],
                delivered_bytes=row["delivered_bytes"],
            ),
        )

    async def record_attempt(
        self, tenant_id: TenantId, period: date | None = None, *, delivered_bytes: int
    ) -> None:
        """Add one attempt and its bytes to this tenant's month.

        A single upsert rather than read-modify-write: attempts for one tenant
        run concurrently across workers, and the addition has to happen inside
        the row lock the insert conflict takes.
        """
        period = period if period is not None else billing_period()
        await self.connection.execute(
            """
            INSERT INTO stafett_tenant_usage (
                tenant_id, period, attempts, delivered_bytes
            )
            VALUES ($1, $2, 1, $3)
            ON CONFLICT (tenant_id, period) DO UPDATE
            SET attempts = stafett_tenant_usage.attempts + 1,
                delivered_bytes = stafett_tenant_usage.delivered_bytes
                    + excluded.delivered_bytes,
                updated_at = now()
            """,
            str(tenant_id),
            period,
            delivered_bytes,
        )

    async def apply_entitlement(self, entitlement: Entitlement) -> None:
        await self.connection.execute(
            """
            INSERT INTO stafett_tenant_billing (
                tenant_id,
                plan,
                billing_status,
                provider_customer_id,
                provider_subscription_id
            )
            VALUES ($1, $2, $3, $4, $5)
            ON CONFLICT (tenant_id) DO UPDATE
            SET plan = excluded.plan,
                billing_status = excluded.billing_status,
                provider_customer_id = excluded.provider_customer_id,
                provider_subscription_id = excluded.provider_subscription_id,
                updated_at = now()
            """,
            str(entitlement.tenant_id),
            entitlement.plan.value,
            entitlement.status.value,
            entitlement.provider_customer_id,
            entitlement.provider_subscription_id,
        )


class PgBillingRepository(BillingPort):
    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def state(self, tenant_id: TenantId, period: date) -> BillingState:
        async with self._pool.acquire() as connection:
            return await BillingQueries(connection).state(tenant_id, period)

    async def record_attempt(
        self, tenant_id: TenantId, period: date | None = None, *, delivered_bytes: int
    ) -> None:
        async with self._pool.acquire() as connection:
            await BillingQueries(connection).record_attempt(
                tenant_id, period, delivered_bytes=delivered_bytes
            )

    async def apply_entitlement(self, entitlement: Entitlement) -> None:
        async with self._pool.acquire() as connection:
            await BillingQueries(connection).apply_entitlement(entitlement)


@dataclass(frozen=True, slots=True)
class _Account:
    plan: Plan = Plan.free
    status: BillingStatus = BillingStatus.ok
    balance_cents: int = 0
    provider_customer_id: str | None = None
    provider_subscription_id: str | None = None


class MemoryBillingRepository(BillingPort):
    """Ephemeral meter for tests and demos (mirrors ADR 0005).

    ``set_account`` is the test helper; production writes go through
    ``apply_entitlement`` so a webhook and a staff toggle share one path.
    """

    def __init__(self) -> None:
        self._accounts: dict[TenantId, _Account] = {}
        self._usage: dict[tuple[TenantId, date], UsageTotals] = {}
        self._lock = asyncio.Lock()

    def set_account(
        self,
        tenant_id: TenantId,
        *,
        plan: Plan = Plan.free,
        status: BillingStatus = BillingStatus.ok,
        balance_cents: int = 0,
        provider_customer_id: str | None = None,
        provider_subscription_id: str | None = None,
    ) -> None:
        self._accounts[tenant_id] = _Account(
            plan=plan,
            status=status,
            balance_cents=balance_cents,
            provider_customer_id=provider_customer_id,
            provider_subscription_id=provider_subscription_id,
        )

    async def apply_entitlement(self, entitlement: Entitlement) -> None:
        current = self._accounts.get(entitlement.tenant_id, _Account())
        self._accounts[entitlement.tenant_id] = _Account(
            plan=entitlement.plan,
            status=entitlement.status,
            balance_cents=current.balance_cents,
            provider_customer_id=entitlement.provider_customer_id,
            provider_subscription_id=entitlement.provider_subscription_id,
        )

    async def state(self, tenant_id: TenantId, period: date) -> BillingState:
        stored = self._accounts.get(tenant_id, _Account())
        return BillingState(
            plan=stored.plan,
            status=stored.status,
            balance_cents=stored.balance_cents,
            provider_customer_id=stored.provider_customer_id,
            provider_subscription_id=stored.provider_subscription_id,
            usage=self._usage.get((tenant_id, period), UsageTotals()),
        )

    async def record_attempt(
        self, tenant_id: TenantId, period: date | None = None, *, delivered_bytes: int
    ) -> None:
        async with self._lock:
            period = period if period is not None else billing_period()
            current = self._usage.get((tenant_id, period), UsageTotals())
            self._usage[(tenant_id, period)] = UsageTotals(
                attempts=current.attempts + 1,
                delivered_bytes=current.delivered_bytes + delivered_bytes,
            )
