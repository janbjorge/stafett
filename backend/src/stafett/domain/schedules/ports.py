"""Ports for the schedule domain."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from stafett.domain.jobs.models import Job, TenantId
from stafett.domain.schedules.models import CreateSchedule, Schedule, ScheduleId


@dataclass(frozen=True, slots=True)
class DueFire:
    """One claimed schedule occurrence ready to enqueue."""

    schedule: Schedule
    fire_at: datetime


class ScheduleRepository(Protocol):
    async def insert(self, schedule: Schedule) -> None: ...

    async def get(
        self, tenant_id: TenantId, schedule_id: ScheduleId
    ) -> Schedule | None: ...

    async def list_for_tenant(self, tenant_id: TenantId) -> Sequence[Schedule]: ...

    async def delete(self, tenant_id: TenantId, schedule_id: ScheduleId) -> bool: ...

    async def claim_due(
        self, *, now: datetime, limit: int = 100
    ) -> Sequence[DueFire]:
        """Atomically claim enabled schedules whose ``next_run_at`` is due.

        Implementations must advance ``next_run_at`` / ``last_enqueued_at`` as
        part of the claim so concurrent tickers cannot double-fire. Missed slots
        are skipped: the next run is computed from ``now``, not from the overdue
        ``fire_at``, so worker downtime does not enqueue a backlog.
        """
        ...


class ScheduleServicePort(Protocol):
    async def create(
        self, tenant_id: TenantId, command: CreateSchedule
    ) -> Schedule: ...

    async def get(
        self, tenant_id: TenantId, schedule_id: ScheduleId
    ) -> Schedule: ...

    async def list(self, tenant_id: TenantId) -> Sequence[Schedule]: ...

    async def delete(
        self, tenant_id: TenantId, schedule_id: ScheduleId
    ) -> None: ...

    async def tick(self, *, now: datetime | None = None) -> Sequence[Job]: ...
