from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Protocol

import asyncpg
from pydantic import ConfigDict, JsonValue, TypeAdapter

from stafett.domain.jobs.models import TenantId
from stafett.domain.schedules.cron import next_run_after
from stafett.domain.schedules.models import Schedule, ScheduleId
from stafett.domain.schedules.ports import DueFire, ScheduleRepository


class SupportsScheduleSql(Protocol):
    async def execute(self, query: str, *args: object) -> object: ...

    async def fetch(self, query: str, *args: object) -> list[asyncpg.Record]: ...

    async def fetchrow(self, query: str, *args: object) -> asyncpg.Record | None: ...


@dataclass(frozen=True, slots=True)
class ScheduleQueries:
    connection: SupportsScheduleSql

    async def insert(self, schedule: Schedule) -> None:
        await self.connection.execute(
            """
            INSERT INTO stafett_schedules (
                id, tenant_id, name, cron_expression, url, payload,
                headers, priority, enabled, next_run_at, last_enqueued_at,
                created_at
            )
            VALUES (
                $1, $2, $3, $4, $5, $6::jsonb, $7::jsonb, $8, $9, $10, $11, $12
            )
            """,
            schedule.id,
            str(schedule.tenant_id),
            schedule.name,
            schedule.cron_expression,
            schedule.url,
            schedule.payload,
            dict(schedule.headers),
            schedule.priority,
            schedule.enabled,
            schedule.next_run_at,
            schedule.last_enqueued_at,
            schedule.created_at,
        )

    async def get(
        self, tenant_id: TenantId, schedule_id: ScheduleId
    ) -> Schedule | None:
        row = await self.connection.fetchrow(
            """
            SELECT *
            FROM stafett_schedules
            WHERE tenant_id = $1 AND id = $2
            """,
            str(tenant_id),
            schedule_id,
        )
        return None if row is None else _schedule_from_record(row)

    async def list_for_tenant(self, tenant_id: TenantId) -> Sequence[Schedule]:
        rows = await self.connection.fetch(
            """
            SELECT *
            FROM stafett_schedules
            WHERE tenant_id = $1
            ORDER BY created_at DESC
            """,
            str(tenant_id),
        )
        return tuple(_schedule_from_record(row) for row in rows)

    async def delete(self, tenant_id: TenantId, schedule_id: ScheduleId) -> bool:
        result = await self.connection.execute(
            """
            DELETE FROM stafett_schedules
            WHERE tenant_id = $1 AND id = $2
            """,
            str(tenant_id),
            schedule_id,
        )
        return result == "DELETE 1"

    async def claim_due(self, *, now: datetime, limit: int = 100) -> Sequence[DueFire]:
        rows = await self.connection.fetch(
            """
            SELECT *
            FROM stafett_schedules
            WHERE enabled AND next_run_at <= $1
            ORDER BY next_run_at
            FOR UPDATE SKIP LOCKED
            LIMIT $2
            """,
            now,
            limit,
        )
        claimed: list[DueFire] = []
        for row in rows:
            schedule = _schedule_from_record(row)
            fire_at = schedule.next_run_at
            new_next = next_run_after(schedule.cron_expression, now)
            await self.connection.execute(
                """
                UPDATE stafett_schedules
                SET next_run_at = $2,
                    last_enqueued_at = $3
                WHERE id = $1
                """,
                schedule.id,
                new_next,
                fire_at,
            )
            claimed.append(
                DueFire(
                    schedule=replace(
                        schedule,
                        next_run_at=new_next,
                        last_enqueued_at=fire_at,
                    ),
                    fire_at=fire_at,
                )
            )
        return tuple(claimed)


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

    async def claim_due(self, *, now: datetime, limit: int = 100) -> Sequence[DueFire]:
        async with self.pool.acquire() as connection:
            async with connection.transaction():
                return await ScheduleQueries(connection).claim_due(now=now, limit=limit)


# The two JSONB columns are the only part of a schedule row Postgres does not
# type for us: everything else arrives as the column type declared in the
# schema. Validate them rather than trusting the shape, and strictly: these
# were written from validated request models, so a header value that needs
# stringifying to fit is a row we did not write.
_STRICT = ConfigDict(strict=True)
_PAYLOAD: TypeAdapter[JsonValue] = TypeAdapter(JsonValue, config=_STRICT)
_HEADERS = TypeAdapter(dict[str, str], config=_STRICT)


def _schedule_from_record(row: asyncpg.Record) -> Schedule:
    return Schedule(
        id=ScheduleId(row["id"]),
        tenant_id=TenantId(row["tenant_id"]),
        name=row["name"],
        cron_expression=row["cron_expression"],
        url=row["url"],
        payload=_PAYLOAD.validate_python(row["payload"]),
        headers=_HEADERS.validate_python(row["headers"]),
        priority=row["priority"],
        enabled=row["enabled"],
        next_run_at=row["next_run_at"],
        last_enqueued_at=row["last_enqueued_at"],
        created_at=row["created_at"],
    )
