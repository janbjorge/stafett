"""Input ports exposed by the job domain."""

from __future__ import annotations

from typing import Protocol

from stafett.domain.jobs.delivery import DeliveryOutcome
from stafett.domain.jobs.models import EnqueueJob, Job, JobId, TenantId
from stafett.domain.jobs.views import JobState


class JobServicePort(Protocol):
    async def enqueue(self, tenant_id: TenantId, command: EnqueueJob) -> Job: ...

    async def get(self, tenant_id: TenantId, job_id: JobId) -> JobState: ...

    async def delete(self, tenant_id: TenantId, job_id: JobId) -> bool: ...


class DeliveryServicePort(Protocol):
    async def deliver(self, job: Job) -> DeliveryOutcome: ...
