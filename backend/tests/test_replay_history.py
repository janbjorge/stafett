"""Replaying a dead job must extend its delivery history, never restart it.

The engine resets its own attempt counter on requeue, which is what gives a
replayed job a fresh retry budget. The count an operator sees is taken from
``pgqueuer_log`` instead, which is append-only, so it keeps climbing across
replays. That is what ``attempt_offset`` used to buy by hand.
"""

from __future__ import annotations

from datetime import timedelta

import httpx2
import pytest
from pgqueuer import PgQueuer
from pgqueuer.types import QueueExecutionMode

from stafett.adapters.http import HttpxCallbackClient, StandardWebhooksSigner
from stafett.adapters.persistence import (
    PgAttemptHistory,
    open_connection,
    open_pool,
)
from stafett.adapters.queue.pgqueuer_backend import PgQueuerBackend
from stafett.adapters.queue.pgqueuer_worker import register_delivery_entrypoint
from stafett.domain.jobs import (
    DeliveryService,
    Job,
    JobStatus,
    RetryPolicy,
    TenantId,
)
from stafett.domain.jobs.errors import JobNotReplayableError

SIGNER = StandardWebhooksSigner.from_secret("whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw")
TENANT = TenantId("integration")


async def test_replay_is_rejected_for_a_job_that_is_not_dead(dsn: str) -> None:
    job = Job(tenant_id=TENANT, url="https://example.com/hook")

    async with open_pool(dsn, max_size=4) as pool:
        backend = PgQueuerBackend(pool)
        await backend.enqueue(job)
        # Guarded on the engine row being held, re-read under a lock, so a
        # double-submitted replay cannot disturb a job already flying again.
        with pytest.raises(JobNotReplayableError):
            await backend.requeue(job.id)


async def test_replayed_job_delivers_and_keeps_a_full_attempt_log(
    dsn: str,
) -> None:
    """End-to-end: fail into the DLQ, replay, then succeed."""
    responses = [503, 503, 204]
    sent: list[str] = []

    def callback(request: httpx2.Request) -> httpx2.Response:
        sent.append(str(request.url))
        return httpx2.Response(responses[min(len(sent) - 1, len(responses) - 1)])

    job = Job(tenant_id=TENANT, url="https://customer.example/orders")

    async with (
        open_pool(dsn, max_size=4) as pool,
        open_connection(dsn) as listener,
        httpx2.AsyncClient(transport=httpx2.MockTransport(callback)) as client,
    ):
        backend = PgQueuerBackend(pool)
        delivery = DeliveryService(
            backend,
            HttpxCallbackClient(client, SIGNER),
            RetryPolicy(
                max_attempts=2, initial_delay=timedelta(), max_delay=timedelta()
            ),
        )

        async def drain() -> None:
            pgqueuer = PgQueuer.from_asyncpg_connection(listener)
            register_delivery_entrypoint(pgqueuer, backend, delivery)
            await pgqueuer.qm.run(
                mode=QueueExecutionMode.drain,
                dequeue_timeout=timedelta(milliseconds=100),
                log_aggregation_interval=timedelta(0),
            )

        await backend.enqueue(job)
        await drain()

        dead = await backend.get(TENANT, job.id)
        assert dead is not None
        assert dead.status is JobStatus.dead
        assert dead.attempts == 2

        await backend.requeue(job.id)
        await drain()

        delivered = await backend.get(TENANT, job.id)
        assert delivered is not None
        assert delivered.status is JobStatus.delivered
        # Attempt 3 overall: the replay continued the count rather than
        # restarting it, even though the engine's own counter went back to 0.
        assert delivered.attempts == 3

        history = await PgAttemptHistory(pool).list_for_job(job.id)

    assert [(a.attempt, a.disposition.value) for a in history] == [
        (1, "retry"),
        (2, "dead"),
        (3, "delivered"),
    ]
