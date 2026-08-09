"""Polling shim for driving ``InMemoryBackend`` in tests.

Production pgqueuer drives ``DeliveryServicePort.deliver`` directly; nothing in
the shipped app needs a poll loop. Tests that exercise delivery against the
in-memory backend need something to pull due jobs and hand them to the
delivery service, which is all this does.
"""

from __future__ import annotations

from dataclasses import dataclass

from stafett.domain.jobs.ports.input import DeliveryServicePort
from stafett.domain.jobs.ports.output import QueueBackend


@dataclass(frozen=True, slots=True)
class PollingWorker:
    queue: QueueBackend
    delivery: DeliveryServicePort
    batch_size: int = 10

    async def poll_once(self) -> int:
        jobs = await self.queue.acquire_due(limit=self.batch_size)
        for job in jobs:
            await self.delivery.deliver(job)
        return len(jobs)
