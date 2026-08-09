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


class MemoryBillingRepository(BillingPort):
    """Ephemeral meter for tests and demos (mirrors ADR 0005).

    ``set_account`` has no Postgres counterpart on purpose: nothing in the
    product writes a plan yet, so this exists to let a test put a tenant on a
    plan or past due without a provider.
    """

    def __init__(self) -> None:
        self._accounts: dict[TenantId, tuple[Plan, BillingStatus, int]] = {}
        self._usage: dict[tuple[TenantId, date], UsageTotals] = {}
        self._lock = asyncio.Lock()

    def set_account(
        self,
        tenant_id: TenantId,
        *,
        plan: Plan = Plan.free,
        status: BillingStatus = BillingStatus.ok,
        balance_cents: int = 0,
    ) -> None:
        self._accounts[tenant_id] = (plan, status, balance_cents)

    async def state(self, tenant_id: TenantId, period: date) -> BillingState:
        plan, status, balance = self._accounts.get(
            tenant_id, (Plan.free, BillingStatus.ok, 0)
        )
        return BillingState(
            plan=plan,
            status=status,
            balance_cents=balance,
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
