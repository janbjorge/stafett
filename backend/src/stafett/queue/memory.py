"""In-memory backend for tests and an optional ephemeral demo (decision 0005).

Not durable, not multi-process — never the free tier.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

from stafett.models import Job, JobId, JobStatus, TenantId
from stafett.queue.base import QueueBackend


class InMemoryBackend(QueueBackend):
    def __init__(self) -> None:
        self._jobs: dict[JobId, Job] = {}
        self._lock = asyncio.Lock()

    async def enqueue(self, job: Job) -> None:
        async with self._lock:
            self._jobs[job.id] = job

    async def get(self, tenant_id: TenantId, job_id: JobId) -> Job | None:
        job = self._jobs.get(job_id)
        if job is None or job.tenant_id != tenant_id:
            return None
        return job

    async def acquire_due(self, *, limit: int) -> list[Job]:
        now = datetime.now(UTC)
        claimed: list[Job] = []
        async with self._lock:
            for job in self._jobs.values():
                if len(claimed) >= limit:
                    break
                if job.status is JobStatus.queued and job.execute_after <= now:
                    job.status = JobStatus.delivering
                    job.attempts += 1
                    claimed.append(job)
        return claimed

    async def complete(
        self, job_id: JobId, *, status: JobStatus, attempts: int
    ) -> None:
        async with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            job.status = status
            job.attempts = attempts
