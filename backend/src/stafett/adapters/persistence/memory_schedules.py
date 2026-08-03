"""In-memory schedule repository for tests and demos."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime

from stafett.domain.jobs.models import TenantId
from stafett.domain.schedules.cron import next_run_after
from stafett.domain.schedules.models import Schedule, ScheduleId
from stafett.domain.schedules.ports import DueFire, ScheduleRepository


class InMemoryScheduleRepository(ScheduleRepository):
    def __init__(self) -> None:
        self._schedules: dict[ScheduleId, Schedule] = {}
        self._lock = asyncio.Lock()

    async def insert(self, schedule: Schedule) -> None:
        async with self._lock:
            self._schedules[schedule.id] = schedule

    async def get(
        self, tenant_id: TenantId, schedule_id: ScheduleId
    ) -> Schedule | None:
        schedule = self._schedules.get(schedule_id)
        if schedule is None or schedule.tenant_id != tenant_id:
            return None
        return schedule

    async def list_for_tenant(self, tenant_id: TenantId) -> Sequence[Schedule]:
        return tuple(
            sorted(
                (
                    schedule
                    for schedule in self._schedules.values()
                    if schedule.tenant_id == tenant_id
                ),
                key=lambda schedule: schedule.created_at,
                reverse=True,
            )
        )

    async def delete(self, tenant_id: TenantId, schedule_id: ScheduleId) -> bool:
        async with self._lock:
            schedule = self._schedules.get(schedule_id)
            if schedule is None or schedule.tenant_id != tenant_id:
                return False
            del self._schedules[schedule_id]
            return True

    async def claim_due(
        self, *, now: datetime, limit: int = 100
    ) -> Sequence[DueFire]:
        async with self._lock:
            due = sorted(
                (
                    schedule
                    for schedule in self._schedules.values()
                    if schedule.enabled and schedule.next_run_at <= now
                ),
                key=lambda schedule: schedule.next_run_at,
            )[:limit]
            claimed: list[DueFire] = []
            for schedule in due:
                fire_at = schedule.next_run_at
                new_next = next_run_after(schedule.cron_expression, now)
                updated = replace(
                    schedule,
                    next_run_at=new_next,
                    last_enqueued_at=fire_at,
                )
                self._schedules[schedule.id] = updated
                claimed.append(DueFire(schedule=updated, fire_at=fire_at))
            return tuple(claimed)
