"""Replaying a dead job must extend its delivery history, never overwrite it.

``stafett_delivery_attempts`` is UNIQUE (job_id, attempt) and upserts on
conflict, while pgqueuer counts attempts per queue entry and so restarts at 1
for the new entry a replay creates. Without ``attempt_offset`` the first replay
attempt would silently overwrite the record of the original attempt 1.
"""

from __future__ import annotations

from datetime import timedelta

import httpx2
from pgqueuer import PgQueuer
from pgqueuer.types import QueueExecutionMode

from stafett.adapters.http import (
    HttpxCallbackClient,
    StandardWebhooksSigner,
    TenantFingerprint,
)
from stafett.adapters.persistence import (
    DeliveryAttemptLogQueries,
    JobQueries,
    PgDeliveryAttemptLog,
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
from stafett.domain.jobs.delivery import DeliveryAttempt, DeliveryDisposition
from stafett.domain.jobs.models import utcnow
from stafett.domain.jobs.service import ReplayService

SIGNER = StandardWebhooksSigner.from_secret("whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw")
FINGERPRINTER = TenantFingerprint.from_secret("whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw")
TENANT = TenantId("integration")
EXHAUSTED_ATTEMPTS = 3


async def test_replay_attempt_numbers_do_not_overwrite_history(dsn: str) -> None:
    job = Job(
        tenant_id=TENANT,
        url="https://example.com/hook",
        status=JobStatus.dead,
        attempts=EXHAUSTED_ATTEMPTS,
    )

    async with open_pool(dsn, max_size=4) as pool:
        async with pool.acquire() as connection:
            jobs = JobQueries(connection)
            log = DeliveryAttemptLogQueries(connection)

            await jobs.insert(job)
            for attempt in range(1, EXHAUSTED_ATTEMPTS + 1):
                await log.record(
                    DeliveryAttempt(
                        job_id=job.id,
                        attempt=attempt,
                        disposition=DeliveryDisposition.retry,
                        status_code=503,
                        error=None,
                        latency_ms=120,
                        response_snippet="first cycle",
                    )
                )

            # Replay: the offset advances to the attempts already spent.
            assert await jobs.requeue(job.id, execute_after=utcnow()) is True
            replayed = await jobs.get(TENANT, job.id)
            assert replayed is not None
            assert replayed.status is JobStatus.queued
            assert replayed.attempt_offset == EXHAUSTED_ATTEMPTS

            # The worker's numbering for the new cycle's first attempt.
            next_attempt = replayed.attempt_offset + 1
            await log.record(
                DeliveryAttempt(
                    job_id=job.id,
                    attempt=next_attempt,
                    disposition=DeliveryDisposition.delivered,
                    status_code=200,
                    error=None,
                    latency_ms=95,
                    response_snippet="replay",
                )
            )

            history = await log.list_for_job(job.id)

    assert [attempt.attempt for attempt in history] == [1, 2, 3, 4]
    # The original cycle is intact rather than upserted away.
    assert [a.response_snippet for a in history[:EXHAUSTED_ATTEMPTS]] == [
        "first cycle"
    ] * EXHAUSTED_ATTEMPTS
    assert history[-1].response_snippet == "replay"
    assert history[-1].disposition is DeliveryDisposition.delivered


async def test_replay_is_rejected_for_a_job_that_is_not_dead(dsn: str) -> None:
    job = Job(tenant_id=TENANT, url="https://example.com/hook")

    async with open_pool(dsn, max_size=4) as pool:
        async with pool.acquire() as connection:
            await JobQueries(connection).insert(job)
            # Guarded on status='dead', so a queued job matches no row. This is
            # also what makes a double-submitted replay safe.
            assert (
                await JobQueries(connection).requeue(job.id, execute_after=utcnow())
                is False
            )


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
            HttpxCallbackClient(client, SIGNER, FINGERPRINTER),
            RetryPolicy(
                max_attempts=2, initial_delay=timedelta(), max_delay=timedelta()
            ),
            PgDeliveryAttemptLog(pool),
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

        await ReplayService(backend).replay(TENANT, job.id)
        await drain()

        delivered = await backend.get(TENANT, job.id)
        assert delivered is not None
        assert delivered.status is JobStatus.delivered
        # Attempt 3 overall: the replay continued numbering.
        assert delivered.attempts == 3

        async with pool.acquire() as connection:
            history = await DeliveryAttemptLogQueries(connection).list_for_job(job.id)

    assert [(a.attempt, a.disposition.value) for a in history] == [
        (1, "retry"),
        (2, "dead"),
        (3, "delivered"),
    ]
