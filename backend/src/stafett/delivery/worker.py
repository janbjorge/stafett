"""Push worker: claim due jobs, POST to the caller's callback, ack on 2xx.

Backend-agnostic — talks to the ``QueueBackend`` port only. Retries, backoff,
signing, and DLQ are Phase 2; here a non-2xx or transport error just marks the
job ``failed``.

Never log payloads, callback URLs, or headers (they can carry secrets).
"""

from __future__ import annotations

import httpx

from stafett.models import Job, JobStatus
from stafett.queue import QueueBackend


class DeliveryWorker:
    def __init__(
        self,
        backend: QueueBackend,
        client: httpx.AsyncClient,
        *,
        batch_size: int = 10,
    ) -> None:
        self._backend = backend
        self._client = client
        self._batch_size = batch_size

    async def poll_once(self) -> int:
        """Process one batch of due jobs. Returns how many were handled."""
        jobs = await self._backend.acquire_due(limit=self._batch_size)
        for job in jobs:
            await self._deliver(job)
        return len(jobs)

    async def _deliver(self, job: Job) -> None:
        try:
            response = await self._client.post(
                str(job.callback_url),
                json=job.payload,
                headers=job.headers,
            )
        except httpx.HTTPError:
            await self._backend.complete(
                job.id, status=JobStatus.failed, attempts=job.attempts
            )
            return

        status = (
            JobStatus.delivered
            if response.is_success
            else JobStatus.failed
        )
        await self._backend.complete(job.id, status=status, attempts=job.attempts)
