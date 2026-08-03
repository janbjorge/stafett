"""Output ports used by the job domain."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Protocol

from stafett.domain.jobs.delivery import CallbackResult, DeliveryAttempt
from stafett.domain.jobs.models import Job, JobId, JobStatus, TenantId


class QueueBackend(Protocol):
    async def enqueue(self, job: Job) -> None: ...

    async def get(self, tenant_id: TenantId, job_id: JobId) -> Job | None: ...

    async def acquire_due(self, *, limit: int) -> list[Job]: ...

    async def complete(
        self, job_id: JobId, *, status: JobStatus, attempts: int
    ) -> None: ...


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
