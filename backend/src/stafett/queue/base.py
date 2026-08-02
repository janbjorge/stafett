"""The queue port.

Stafett's domain talks to this Protocol only; no queue engine leaks above it
(decision 0003). Kept intentionally small — add operations when a delivery path
actually needs them, not speculatively.
"""

from __future__ import annotations

from typing import Protocol

from stafett.models import Job, JobId, JobStatus, TenantId


class QueueBackend(Protocol):
    async def enqueue(self, job: Job) -> None:
        """Persist a new job."""
        ...

    async def get(self, tenant_id: TenantId, job_id: JobId) -> Job | None:
        """Fetch one job, scoped to its tenant (0004). None if absent."""
        ...

    async def acquire_due(self, *, limit: int) -> list[Job]:
        """Claim up to ``limit`` due jobs, marking them ``delivering``.

        "Due" = status ``queued`` and ``execute_after`` in the past. Each claim
        counts as an attempt (``attempts`` incremented).
        """
        ...

    async def complete(
        self, job_id: JobId, *, status: JobStatus, attempts: int
    ) -> None:
        """Record a terminal-for-now outcome for a claimed job."""
        ...
