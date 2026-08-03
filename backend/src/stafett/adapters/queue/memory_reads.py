"""In-memory ``JobReadPort`` so the control plane runs without Postgres.

Tests and demos only, same standing as ``InMemoryBackend`` (ADR 0005). The
aggregates here mirror the SQL in
``stafett.adapters.persistence.read_models`` closely enough that a template
rendered against either adapter looks the same.
"""

from __future__ import annotations

import statistics
from collections.abc import Iterable, Sequence
from datetime import timedelta
from urllib.parse import urlsplit

from stafett.adapters.persistence.read_models import ROLLING_WINDOW
from stafett.adapters.queue.memory import InMemoryBackend, InMemoryDeliveryLog
from stafett.domain.jobs.delivery import DeliveryAttempt, DeliveryDisposition
from stafett.domain.jobs.models import Job, JobStatus, TenantId, utcnow
from stafett.domain.jobs.ports.output import JobReadPort
from stafett.domain.jobs.views import (
    DeadJob,
    DeadLetterPage,
    EndpointHealth,
    JobPage,
    JobSummary,
    QueueMetrics,
    StatusCounts,
    Throughput,
    ThroughputBucket,
)


class InMemoryJobReadModel(JobReadPort):
    def __init__(
        self, backend: InMemoryBackend, attempts: InMemoryDeliveryLog
    ) -> None:
        self._backend = backend
        self._attempts = attempts

    # The in-memory Job carries no updated_at; created_at is the best available
    # stand-in for freshness ordering.
    @staticmethod
    def _summary(job: Job) -> JobSummary:
        return JobSummary(
            id=job.id,
            callback_url=job.callback_url,
            status=job.status,
            attempts=job.attempts,
            created_at=job.created_at,
            updated_at=job.created_at,
        )

    def _ordered(self, tenant_id: TenantId) -> list[Job]:
        return sorted(
            self._backend.snapshot(tenant_id),
            key=lambda job: (job.created_at, str(job.id)),
            reverse=True,
        )

    async def metrics(self, tenant_id: TenantId) -> QueueMetrics:
        jobs = self._backend.snapshot(tenant_id)
        cutoff = utcnow() - ROLLING_WINDOW
        return QueueMetrics(
            queued=sum(1 for j in jobs if j.status is JobStatus.queued),
            retrying=sum(1 for j in jobs if j.status is JobStatus.retrying),
            dead=sum(1 for j in jobs if j.status is JobStatus.dead),
            delivered_24h=sum(
                1
                for j in jobs
                if j.status is JobStatus.delivered and j.created_at >= cutoff
            ),
        )

    async def status_counts(self, tenant_id: TenantId) -> StatusCounts:
        counts: dict[JobStatus, int] = {}
        for job in self._backend.snapshot(tenant_id):
            counts[job.status] = counts.get(job.status, 0) + 1
        return StatusCounts(counts)

    async def page(
        self,
        tenant_id: TenantId,
        *,
        status: JobStatus | None = None,
        search: str | None = None,
        limit: int = 25,
        offset: int = 0,
    ) -> JobPage:
        matched = [
            job
            for job in self._ordered(tenant_id)
            if (status is None or job.status is status)
            and _matches(job, search)
        ]
        window = matched[offset : offset + limit]
        return JobPage(
            items=[self._summary(job) for job in window],
            total=len(matched),
            limit=limit,
            offset=offset,
        )

    async def recent(
        self, tenant_id: TenantId, *, limit: int = 5
    ) -> Sequence[JobSummary]:
        return [self._summary(job) for job in self._ordered(tenant_id)[:limit]]

    async def throughput(
        self, tenant_id: TenantId, *, minutes: int = 60, buckets: int = 20
    ) -> Throughput:
        if buckets < 1 or minutes < 1:
            return Throughput()

        step = timedelta(minutes=minutes) / buckets
        end_at = utcnow()
        start_at = end_at - timedelta(minutes=minutes)
        owned = {job.id for job in self._backend.snapshot(tenant_id)}

        counted = [0] * buckets
        for attempt in self._attempts.attempts:
            if attempt.job_id not in owned:
                continue
            if not start_at <= attempt.created_at < end_at:
                continue
            index = int((attempt.created_at - start_at) / step)
            if 0 <= index < buckets:
                counted[index] += 1

        return Throughput(
            buckets=tuple(
                ThroughputBucket(start=start_at + step * index, count=count)
                for index, count in enumerate(counted)
            )
        )

    async def endpoint_health(
        self, tenant_id: TenantId, *, limit: int = 3
    ) -> Sequence[EndpointHealth]:
        cutoff = utcnow() - ROLLING_WINDOW
        hosts: dict[str, list[DeliveryAttempt]] = {}
        by_id = {job.id: job for job in self._backend.snapshot(tenant_id)}

        for attempt in self._attempts.attempts:
            job = by_id.get(attempt.job_id)
            if job is None or attempt.created_at < cutoff:
                continue
            hosts.setdefault(_host(job.callback_url), []).append(attempt)

        health = [
            EndpointHealth(
                host=host,
                delivered=_count(attempts, DeliveryDisposition.delivered),
                total=len(attempts),
                dead=_count(attempts, DeliveryDisposition.dead),
                p50_latency_ms=_median_latency(attempts),
            )
            for host, attempts in hosts.items()
        ]
        health.sort(key=lambda item: (-item.dead, -item.total, item.host))
        return health[:limit]

    async def dead_letter(
        self, tenant_id: TenantId, *, limit: int = 25, offset: int = 0
    ) -> DeadLetterPage:
        dead = [
            job for job in self._ordered(tenant_id) if job.status is JobStatus.dead
        ]
        window = dead[offset : offset + limit]
        return DeadLetterPage(
            items=[
                DeadJob(
                    id=job.id,
                    callback_url=job.callback_url,
                    attempts=job.attempts,
                    last_error=self._last_error(job),
                    died_at=job.created_at,
                )
                for job in window
            ],
            total=len(dead),
        )

    def _last_error(self, job: Job) -> str | None:
        attempts = [a for a in self._attempts.attempts if a.job_id == job.id]
        if not attempts:
            return None
        last = max(attempts, key=lambda a: a.attempt)
        if last.error:
            return last.error
        return None if last.status_code is None else f"HTTP {last.status_code}"


def _matches(job: Job, search: str | None) -> bool:
    if search is None:
        return True
    term = search.strip()
    if not term:
        return True
    if term.startswith("jb_"):
        term = term[3:]
    term = term.lower()
    return (
        term in job.callback_url.lower()
        or str(job.id).replace("-", "").startswith(term)
    )


def _host(url: str) -> str:
    parts = urlsplit(url)
    name = parts.hostname or url
    return f"{name}:{parts.port}" if parts.port else name


def _count(
    attempts: Iterable[DeliveryAttempt], disposition: DeliveryDisposition
) -> int:
    return sum(1 for attempt in attempts if attempt.disposition is disposition)


def _median_latency(attempts: Sequence[DeliveryAttempt]) -> int | None:
    latencies = [attempt.latency_ms for attempt in attempts]
    if not latencies:
        return None
    return int(statistics.median_low(latencies))
