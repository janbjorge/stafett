"""Ephemeral queue adapter for tests and demos only (ADR 0001).

Against Postgres the engine owns status, attempts, and the attempt history, and
Stafett keeps only a ledger row. There is no engine here, so this adapter plays
both parts: it stores whole ``Job`` values and the attempts made against them.

Statuses are stored engine-style, cloning pgqueuer's retry mechanics: a retry
is requeued as ``queued`` with a backoff ``execute_after``, and ``retrying`` is
never stored — it is derived at the read boundary exactly like the
``stafett_job_state`` view derives it (a queued row with attempts behind it).
That keeps ``acquire_due`` able to reclaim retries and replays, and keeps the
two backends reporting the same status for the same history.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

from stafett.domain.jobs.delivery import DeliveryAttempt, DeliveryOutcome
from stafett.domain.jobs.errors import (
    DuplicateDedupeKeyError,
    JobNotFoundError,
    JobNotReplayableError,
)
from stafett.domain.jobs.models import (
    Job,
    JobId,
    JobStatus,
    RecentEnqueues,
    TenantId,
)
from stafett.domain.jobs.ports.output import AttemptHistoryPort, QueueBackend
from stafett.domain.jobs.views import JobState

_ACTIVE = frozenset({JobStatus.queued, JobStatus.delivering, JobStatus.retrying})


class InMemoryBackend(QueueBackend):
    def __init__(self) -> None:
        self._jobs: dict[JobId, Job] = {}
        self._updated: dict[JobId, datetime] = {}
        self.attempts: list[DeliveryAttempt] = []
        self._lock = asyncio.Lock()

    async def enqueue(self, job: Job) -> None:
        async with self._lock:
            self._reject_if_dedupe_active(job.engine_dedupe_key)
            self._store(job)

    async def get(self, tenant_id: TenantId, job_id: JobId) -> JobState | None:
        job = self._jobs.get(job_id)
        if job is None or job.tenant_id != tenant_id:
            return None
        return self._state(self._presented(job))

    def snapshot(self, tenant_id: TenantId) -> list[Job]:
        return [
            self._presented(job)
            for job in self._jobs.values()
            if job.tenant_id == tenant_id
        ]

    def updated_at(self, job_id: JobId) -> datetime | None:
        return self._updated.get(job_id)

    async def acquire_due(self, *, limit: int) -> list[Job]:
        now = datetime.now(UTC)
        claimed: list[Job] = []
        async with self._lock:
            candidates = sorted(
                (
                    job
                    for job in self._jobs.values()
                    if job.status is JobStatus.queued and job.execute_after <= now
                ),
                key=lambda job: (job.created_at, str(job.id)),
            )
            for job in candidates:
                if len(claimed) >= limit:
                    break
                updated = replace(
                    job,
                    status=JobStatus.delivering,
                    attempts=job.attempts + 1,
                    cycle_attempts=job.cycle_attempts + 1,
                )
                self._store(updated)
                claimed.append(updated)
        return claimed

    async def record_attempt(
        self, job: Job, *, status: JobStatus, outcome: DeliveryOutcome
    ) -> None:
        async with self._lock:
            stored = self._jobs.get(job.id)
            if stored is not None:
                if status is JobStatus.retrying:
                    # Clone the engine: a retry is requeued as ``queued`` with
                    # its backoff ETA, so ``acquire_due`` reclaims it when due.
                    updated = replace(
                        stored,
                        status=JobStatus.queued,
                        attempts=job.attempts,
                        execute_after=datetime.now(UTC)
                        + (outcome.retry_delay or timedelta()),
                    )
                else:
                    updated = replace(stored, status=status, attempts=job.attempts)
                self._store(updated)
            self.attempts.append(
                DeliveryAttempt(
                    job_id=job.id,
                    attempt=outcome.attempt,
                    disposition=outcome.disposition,
                    status_code=outcome.status_code,
                    error=outcome.error,
                    latency_ms=outcome.latency_ms,
                    response_snippet=outcome.response_snippet,
                )
            )

    async def requeue(self, job_id: JobId) -> None:
        async with self._lock:
            stored = self._jobs.get(job_id)
            if stored is None or stored.status is not JobStatus.dead:
                raise JobNotReplayableError(job_id)
            # A replay is a fresh delivery cycle, so the retry budget resets
            # while the lifetime attempt count keeps climbing. Stored as
            # ``queued`` like the engine's requeue; with attempts behind it,
            # the derived status reads ``retrying``, matching the SQL view.
            self._store(
                replace(
                    stored,
                    status=JobStatus.queued,
                    cycle_attempts=0,
                    execute_after=datetime.now(UTC),
                )
            )

    async def cancel(self, tenant_id: TenantId, job_id: JobId) -> bool:
        async with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.tenant_id != tenant_id:
                raise JobNotFoundError(job_id)
            # The derived status, so a retrying job (stored ``queued`` with
            # attempts) is refused here just as the Postgres path refuses it
            # after reading the view.
            if self._presented(job).status is not JobStatus.queued:
                return False
            self._store(replace(job, status=JobStatus.canceled))
            return True

    def _store(self, job: Job) -> None:
        self._jobs[job.id] = job
        self._updated[job.id] = datetime.now(UTC)

    @staticmethod
    def _presented(job: Job) -> Job:
        """Mirror ``stafett_job_state``: queued with attempts is ``retrying``."""
        if job.status is JobStatus.queued and job.attempts > 0:
            return replace(job, status=JobStatus.retrying)
        return job

    def _state(self, job: Job) -> JobState:
        last = max(
            (a for a in self.attempts if a.job_id == job.id),
            key=lambda a: a.attempt,
            default=None,
        )
        return JobState(
            id=job.id,
            tenant_id=job.tenant_id,
            url=job.url,
            status=job.status,
            attempts=job.attempts,
            created_at=job.created_at,
            updated_at=self._updated.get(job.id, job.created_at),
            last_status_code=None if last is None else last.status_code,
            last_latency_ms=None if last is None else last.latency_ms,
        )

    def _reject_if_dedupe_active(self, key: str) -> None:
        for existing in self._jobs.values():
            if existing.status in _ACTIVE and existing.engine_dedupe_key == key:
                raise DuplicateDedupeKeyError(key)


@dataclass(frozen=True, slots=True)
class InMemoryTenantUsage:
    """Usage counters over ``InMemoryBackend``. Tests and demos only (ADR 0001)."""

    backend: InMemoryBackend

    async def recent_enqueues(
        self, tenant_id: TenantId, *, since: datetime
    ) -> RecentEnqueues:
        created = [
            job.created_at
            for job in self.backend.snapshot(tenant_id)
            if job.created_at > since
        ]
        return RecentEnqueues(count=len(created), oldest_at=min(created, default=None))

    async def active_count(self, tenant_id: TenantId) -> int:
        return sum(
            1 for job in self.backend.snapshot(tenant_id) if job.status in _ACTIVE
        )


@dataclass(frozen=True, slots=True)
class InMemoryAttemptHistory(AttemptHistoryPort):
    backend: InMemoryBackend

    async def list_for_job(self, job_id: JobId) -> Sequence[DeliveryAttempt]:
        return sorted(
            (a for a in self.backend.attempts if a.job_id == job_id),
            key=lambda a: a.attempt,
        )
