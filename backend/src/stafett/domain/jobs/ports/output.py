"""Output ports used by the job domain."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Protocol

from stafett.domain.jobs.delivery import CallbackResult, DeliveryAttempt
from stafett.domain.jobs.models import Job, JobId, JobStatus, TenantId
from stafett.domain.jobs.views import (
    DeadLetterPage,
    EndpointHealth,
    JobPage,
    JobSummary,
    QueueMetrics,
    StatusCounts,
    Throughput,
)


class QueueBackend(Protocol):
    async def enqueue(self, job: Job) -> None: ...

    async def get(self, tenant_id: TenantId, job_id: JobId) -> Job | None: ...

    async def acquire_due(self, *, limit: int) -> list[Job]: ...

    async def complete(
        self, job_id: JobId, *, status: JobStatus, attempts: int
    ) -> None: ...

    async def requeue(self, job: Job) -> None:
        """Queue an already-stored job for another delivery cycle.

        Used by DLQ replay. Implementations must preserve the job's existing
        attempt history: the delivery log is unique on ``(job_id, attempt)``, so
        a replay has to continue numbering rather than restart at 1.
        """
        ...

    async def cancel(self, tenant_id: TenantId, job_id: JobId) -> bool:
        """Best-effort cancel before the first delivery attempt.

        Returns ``True`` when the job was still ``queued`` and is now
        ``canceled``. Returns ``False`` when the job exists but delivery has
        already started or finished. Raises ``JobNotFoundError`` when the job
        is missing for this tenant.
        """
        ...


class CallbackClientPort(Protocol):
    async def post(
        self,
        callback_url: str,
        *,
        payload: object,
        headers: Mapping[str, str],
        msg_id: str,
    ) -> CallbackResult:
        """Return the callback response metadata.

        ``msg_id`` is the stable webhook identifier (job id) used for
        Standard Webhooks signing. Raise ``CallbackDeliveryError`` when
        transport fails.
        """
        ...


class DeliveryAttemptLogPort(Protocol):
    async def record(self, attempt: DeliveryAttempt) -> None: ...

    async def list_for_job(self, job_id: JobId) -> Sequence[DeliveryAttempt]: ...


class JobReadPort(Protocol):
    """Aggregate reads that back the control plane.

    Separate from ``QueueBackend`` because these are query-side projections
    with no write semantics, and only the dashboard needs them.
    """

    async def metrics(self, tenant_id: TenantId) -> QueueMetrics: ...

    async def status_counts(self, tenant_id: TenantId) -> StatusCounts: ...

    async def page(
        self,
        tenant_id: TenantId,
        *,
        status: JobStatus | None = None,
        search: str | None = None,
        limit: int = 25,
        offset: int = 0,
    ) -> JobPage: ...

    async def recent(
        self, tenant_id: TenantId, *, limit: int = 5
    ) -> Sequence[JobSummary]: ...

    async def throughput(
        self, tenant_id: TenantId, *, minutes: int = 60, buckets: int = 20
    ) -> Throughput: ...

    async def endpoint_health(
        self, tenant_id: TenantId, *, limit: int = 3
    ) -> Sequence[EndpointHealth]: ...

    async def dead_letter(
        self, tenant_id: TenantId, *, limit: int = 25, offset: int = 0
    ) -> DeadLetterPage: ...
