"""Job application services: input-port implementations and units of work."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

from stafett.domain.jobs.errors import CallbackDeliveryError, JobNotFoundError
from stafett.domain.jobs.models import (
    EnqueueJob,
    Job,
    JobId,
    JobStatus,
    TenantId,
    utcnow,
)
from stafett.domain.jobs.ports.output import CallbackClientPort, QueueBackend


@dataclass(frozen=True, slots=True)
class JobService:
    queue: QueueBackend

    async def enqueue(self, tenant_id: TenantId, command: EnqueueJob) -> Job:
        job = Job(
            tenant_id=tenant_id,
            callback_url=command.callback_url,
            payload=command.payload,
            headers=dict(command.headers),
            execute_after=utcnow() + timedelta(seconds=command.delay_seconds),
        )
        await self.queue.enqueue(job)
        return job

    async def get(self, tenant_id: TenantId, job_id: JobId) -> Job:
        job = await self.queue.get(tenant_id, job_id)
        if job is None:
            raise JobNotFoundError(job_id)
        return job


@dataclass(frozen=True, slots=True)
class DeliveryService:
    queue: QueueBackend
    callbacks: CallbackClientPort

    async def deliver(self, job: Job) -> None:
        try:
            status_code = await self.callbacks.post(
                job.callback_url,
                payload=job.payload,
                headers=job.headers,
            )
        except CallbackDeliveryError:
            status = JobStatus.failed
        else:
            status = (
                JobStatus.delivered
                if 200 <= status_code < 300
                else JobStatus.failed
            )
        await self.queue.complete(job.id, status=status, attempts=job.attempts)
