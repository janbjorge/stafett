"""Output ports used by the job domain."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Protocol

from stafett.domain.jobs.delivery import (
    CallbackResult,
    DeliveryAttempt,
    DeliveryOutcome,
)
from stafett.domain.jobs.models import (
    Job,
    JobId,
    JobStatus,
    RecentEnqueues,
    TenantId,
)
from stafett.domain.jobs.views import (
    DeadLetterPage,
    EndpointHealth,
    JobPage,
    JobState,
    JobSummary,
    QueueMetrics,
    StatusCounts,
    Throughput,
)


class QueueBackend(Protocol):
    async def enqueue(self, job: Job) -> None: ...

    async def get(self, tenant_id: TenantId, job_id: JobId) -> JobState | None:
        """Current state of one job.

        Deliberately not a ``Job``: the request body and its headers live in the
        queue entry, which the engine deletes once delivery succeeds, so a
        read-side type cannot promise them. Everything that has to survive a
        delivered job is on the ledger.
        """
        ...

    async def acquire_due(self, *, limit: int) -> list[Job]: ...

    async def record_attempt(
        self, job: Job, *, status: JobStatus, outcome: DeliveryOutcome
    ) -> None:
        """Store what one delivery attempt did.

        ``status`` is what the job becomes, which only the in-memory adapter
        has to act on: against Postgres the engine owns the transition, and
        this write is the attempt's HTTP facts plus the change-feed touch.
        """
        ...

    async def requeue(self, job_id: JobId) -> None:
        """Queue an already-stored job for another delivery cycle.

        Used by DLQ replay. The engine's per-row attempt counter restarts, which
        is what gives the job a fresh retry budget; the displayed attempt count
        keeps climbing because it is counted from the append-only log.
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


class TenantUsagePort(Protocol):
    """Per-tenant counters behind enqueue admission control (ADR 0030)."""

    async def recent_enqueues(
        self, tenant_id: TenantId, *, since: datetime
    ) -> RecentEnqueues: ...

    async def active_count(self, tenant_id: TenantId) -> int:
        """Jobs still owed a delivery: queued, delivering, or retrying."""
        ...


class UsageMeterPort(Protocol):
    """Write side of the billing meter (ADR 0039).

    Lives here rather than in ``domain.billing`` so the delivery service does
    not import that module: ``domain.billing`` implements a ``JobServicePort``
    and therefore imports this package, and the cycle closes the moment
    ``service`` reaches back the other way.

    No billing period in the signature. Which month a count lands in is how the
    meter is stored, not something delivery knows or should decide.
    """

    async def record_attempt(
        self, tenant_id: TenantId, *, delivered_bytes: int
    ) -> None:
        """Add one delivery attempt, and the bytes it put on the wire.

        Called once per attempt, retries included: an attempt is what the price
        bills, because every try does the same work. ``delivered_bytes`` is 0
        when the request never left, so a refused connection is metered as an
        attempt with no data.
        """
        ...


class CallbackClientPort(Protocol):
    async def post(
        self,
        url: str,
        *,
        payload: object,
        headers: Mapping[str, str],
        msg_id: str,
        tenant_id: TenantId,
    ) -> CallbackResult:
        """Return the callback response metadata.

        ``msg_id`` is the stable webhook identifier (job id) used for
        Standard Webhooks signing. ``tenant_id`` is attribution: it ships as the
        ``stafett-tenant`` header (ADR 0035), which is safe only because tenant
        ids are minted opaque. Raise ``CallbackDeliveryError`` when transport
        fails.
        """
        ...


class AttemptHistoryPort(Protocol):
    """Per-attempt history for one job.

    Read-only: attempts are written by the queue engine as it runs them, not by
    Stafett. Against Postgres this reads ``pgqueuer_log``.
    """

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
