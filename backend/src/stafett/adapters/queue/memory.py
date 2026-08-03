"""Ephemeral queue adapter for tests and demos only (ADR 0005)."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime

from stafett.domain.jobs.delivery import DeliveryAttempt
from stafett.domain.jobs.errors import JobNotReplayableError
from stafett.domain.jobs.models import Job, JobId, JobStatus, TenantId
from stafett.domain.jobs.ports.output import DeliveryAttemptLogPort, QueueBackend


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

    def snapshot(self, tenant_id: TenantId) -> list[Job]:
        """Every stored job for a tenant. Read model support; tests/demo only."""
        return [job for job in self._jobs.values() if job.tenant_id == tenant_id]

    async def acquire_due(self, *, limit: int) -> list[Job]:
        now = datetime.now(UTC)
        claimed: list[Job] = []
        async with self._lock:
            for job_id, job in self._jobs.items():
                if len(claimed) >= limit:
                    break
                if job.status is JobStatus.queued and job.execute_after <= now:
                    updated = replace(
                        job,
                        status=JobStatus.delivering,
                        attempts=job.attempts + 1,
                    )
                    self._jobs[job_id] = updated
                    claimed.append(updated)
        return claimed

    async def complete(
        self, job_id: JobId, *, status: JobStatus, attempts: int
    ) -> None:
        async with self._lock:
            job = self._jobs.get(job_id)
            if job is not None:
                self._jobs[job_id] = replace(
                    job,
                    status=status,
                    attempts=attempts,
                )

    async def requeue(self, job: Job) -> None:
        async with self._lock:
            stored = self._jobs.get(job.id)
            if stored is None or stored.status is not JobStatus.dead:
                raise JobNotReplayableError(job.id)
            self._jobs[job.id] = replace(
                stored,
                status=JobStatus.queued,
                attempt_offset=stored.attempts,
                execute_after=datetime.now(UTC),
            )


class InMemoryDeliveryLog(DeliveryAttemptLogPort):
    def __init__(self) -> None:
        self.attempts: list[DeliveryAttempt] = []
        self._lock = asyncio.Lock()

    async def record(self, attempt: DeliveryAttempt) -> None:
        async with self._lock:
            # Mirror the Postgres upsert on (job_id, attempt) so a replay that
            # reuses an attempt number behaves the same in both adapters.
            for index, existing in enumerate(self.attempts):
                if (
                    existing.job_id == attempt.job_id
                    and existing.attempt == attempt.attempt
                ):
                    self.attempts[index] = attempt
                    return
            self.attempts.append(attempt)

    async def list_for_job(self, job_id: JobId) -> Sequence[DeliveryAttempt]:
        return sorted(
            (a for a in self.attempts if a.job_id == job_id),
            key=lambda a: a.attempt,
        )
