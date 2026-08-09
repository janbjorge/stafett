"""Enqueue admission control (ADR 0030): rate limit plus backlog cap.

Wired only in front of the public API path by the composition root. Cron
fires from ``ScheduleService.tick`` go straight to the inner service: a
throttled tick would silently drop occurrences, and the fire-key dedupe
already bounds their volume.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from math import ceil

from stafett.domain.jobs.errors import (
    EnqueueBacklogFullError,
    EnqueueRateLimitedError,
)
from stafett.domain.jobs.models import EnqueueJob, Job, JobId, TenantId, utcnow
from stafett.domain.jobs.ports.input import JobServicePort
from stafett.domain.jobs.ports.output import TenantUsagePort
from stafett.domain.jobs.views import JobState

RATE_WINDOW = timedelta(minutes=1)


@dataclass(frozen=True, slots=True)
class EnqueueLimits:
    rate_per_minute: int = 60
    max_active: int = 1_000


@dataclass(frozen=True, slots=True)
class LimitedJobService:
    """Admission-controlled ``JobServicePort``.

    Checks are read-then-insert, so concurrent enqueues can overshoot a limit
    by a few jobs. That is deliberate: these limits protect the shared queue
    from a flooding tenant, they are not billing-grade accounting.
    """

    inner: JobServicePort
    usage: TenantUsagePort
    limits: EnqueueLimits

    async def enqueue(self, tenant_id: TenantId, command: EnqueueJob) -> Job:
        now = utcnow()
        recent = await self.usage.recent_enqueues(tenant_id, since=now - RATE_WINDOW)
        if recent.count >= self.limits.rate_per_minute:
            raise EnqueueRateLimitedError(
                limit=self.limits.rate_per_minute,
                retry_after_seconds=_seconds_until_slot_frees(recent.oldest_at, now),
            )
        if await self.usage.active_count(tenant_id) >= self.limits.max_active:
            raise EnqueueBacklogFullError(limit=self.limits.max_active)
        return await self.inner.enqueue(tenant_id, command)

    async def get(self, tenant_id: TenantId, job_id: JobId) -> JobState:
        return await self.inner.get(tenant_id, job_id)

    async def delete(self, tenant_id: TenantId, job_id: JobId) -> bool:
        return await self.inner.delete(tenant_id, job_id)


def _seconds_until_slot_frees(oldest_at: datetime | None, now: datetime) -> int:
    if oldest_at is None:
        return int(RATE_WINDOW.total_seconds())
    remaining = (oldest_at + RATE_WINDOW - now).total_seconds()
    return max(1, ceil(remaining))
