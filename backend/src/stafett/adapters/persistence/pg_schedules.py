"""Postgres schedule repository wrapping a connection pool."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

import asyncpg

from stafett.adapters.persistence.schedules import ScheduleQueries
from stafett.domain.jobs.models import TenantId
from stafett.domain.schedules.models import Schedule, ScheduleId
from stafett.domain.schedules.ports import DueFire, ScheduleRepository


@dataclass(frozen=True, slots=True)
class PgScheduleRepository(ScheduleRepository):
    pool: asyncpg.Pool

    async def insert(self, schedule: Schedule) -> None:
        async with self.pool.acquire() as connection:
            await ScheduleQueries(connection).insert(schedule)

    async def get(
        self, tenant_id: TenantId, schedule_id: ScheduleId
    ) -> Schedule | None:
        async with self.pool.acquire() as connection:
            return await ScheduleQueries(connection).get(tenant_id, schedule_id)

    async def list_for_tenant(self, tenant_id: TenantId) -> Sequence[Schedule]:
        async with self.pool.acquire() as connection:
            return await ScheduleQueries(connection).list_for_tenant(tenant_id)

    async def delete(self, tenant_id: TenantId, schedule_id: ScheduleId) -> bool:
        async with self.pool.acquire() as connection:
            return await ScheduleQueries(connection).delete(tenant_id, schedule_id)

    async def claim_due(
        self, *, now: datetime, limit: int = 100
    ) -> Sequence[DueFire]:
        async with self.pool.acquire() as connection:
            async with connection.transaction():
                return await ScheduleQueries(connection).claim_due(
                    now=now, limit=limit
                )
