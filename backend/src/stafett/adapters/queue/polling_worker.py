"""Polling input adapter used by the in-memory slice.

Production pgqueuer will drive ``DeliveryServicePort.deliver`` directly.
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
