"""Schedule application service."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from stafett.domain.jobs.callback_url import assert_safe_callback_url
from stafett.domain.jobs.errors import DuplicateDedupeKeyError
from stafett.domain.jobs.models import (
    MAX_PRIORITY,
    MIN_PRIORITY,
    EnqueueJob,
    Job,
    TenantId,
    utcnow,
)
from stafett.domain.jobs.ports.input import JobServicePort
from stafett.domain.schedules.cron import assert_valid_cron, next_run_after
from stafett.domain.schedules.errors import ScheduleNotFoundError
from stafett.domain.schedules.models import (
    MAX_SCHEDULE_NAME_LENGTH,
    CreateSchedule,
    Schedule,
    ScheduleId,
)
from stafett.domain.schedules.ports import ScheduleRepository


@dataclass(frozen=True, slots=True)
class ScheduleService:
    schedules: ScheduleRepository
    jobs: JobServicePort

    async def create(self, tenant_id: TenantId, command: CreateSchedule) -> Schedule:
        name = command.name.strip()
        if not name:
            raise ValueError("name is required")
        if len(name) > MAX_SCHEDULE_NAME_LENGTH:
            raise ValueError(
                f"name must be at most {MAX_SCHEDULE_NAME_LENGTH} characters"
            )
        if not (MIN_PRIORITY <= command.priority <= MAX_PRIORITY):
            raise ValueError(
                f"priority must be between {MIN_PRIORITY} and {MAX_PRIORITY}"
            )
        expression = assert_valid_cron(command.cron_expression)
        await assert_safe_callback_url(command.callback_url)
        now = utcnow()
        schedule = Schedule(
            tenant_id=tenant_id,
            name=name,
            cron_expression=expression,
            callback_url=command.callback_url,
            payload=command.payload,
            headers=dict(command.headers),
            priority=command.priority,
            next_run_at=next_run_after(expression, now),
            created_at=now,
        )
        await self.schedules.insert(schedule)
        return schedule

    async def get(self, tenant_id: TenantId, schedule_id: ScheduleId) -> Schedule:
        schedule = await self.schedules.get(tenant_id, schedule_id)
        if schedule is None:
            raise ScheduleNotFoundError(schedule_id)
        return schedule

    async def list(self, tenant_id: TenantId) -> Sequence[Schedule]:
        return await self.schedules.list_for_tenant(tenant_id)

    async def delete(self, tenant_id: TenantId, schedule_id: ScheduleId) -> None:
        if not await self.schedules.delete(tenant_id, schedule_id):
            raise ScheduleNotFoundError(schedule_id)

    async def tick(self, *, now: datetime | None = None) -> Sequence[Job]:
        """Enqueue a delivery job for every due schedule."""
        moment = now or utcnow()
        due = await self.schedules.claim_due(now=moment)
        enqueued: list[Job] = []
        for fire in due:
            schedule = fire.schedule
            try:
                job = await self.jobs.enqueue(
                    schedule.tenant_id,
                    EnqueueJob(
                        callback_url=schedule.callback_url,
                        payload=schedule.payload,
                        headers=schedule.headers,
                        priority=schedule.priority,
                        # Bound this fire so a slow/overlapping tick cannot
                        # enqueue the same occurrence twice.
                        dedupe_key=schedule.fire_dedupe_key(fire.fire_at),
                    ),
                )
            except DuplicateDedupeKeyError:
                # Another ticker already enqueued this occurrence.
                continue
            enqueued.append(job)
        return tuple(enqueued)
