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
    PgDeliveryAttemptLog,
    open_connection,
    open_pool,
)
from stafett.adapters.queue.pgqueuer_backend import PgQueuerBackend
from stafett.adapters.queue.pgqueuer_worker import register_delivery_entrypoint
from stafett.domain.jobs import DeliveryService, Job, JobStatus, RetryPolicy, TenantId

SIGNER = StandardWebhooksSigner.from_secret("whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw")
FINGERPRINTER = TenantFingerprint.from_secret("whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw")


async def test_pgqueuer_delivers_enqueued_job_and_updates_status(dsn: str) -> None:
    hits: list[str] = []

    def callback(request: httpx2.Request) -> httpx2.Response:
        hits.append(str(request.url))
        return httpx2.Response(204)

    job = Job(
        tenant_id=TenantId("integration"),
        url="https://customer.example/jobs",
        payload={"order_id": "o-123"},
    )

    async with (
        open_pool(dsn, max_size=4) as pool,
        open_connection(dsn) as listener,
    ):
        backend = PgQueuerBackend(pool)
        await backend.enqueue(job)

        queued = await backend.get(job.tenant_id, job.id)
        assert queued is not None
        assert queued.status is JobStatus.queued

        async with httpx2.AsyncClient(
            transport=httpx2.MockTransport(callback)
        ) as client:
            delivery = DeliveryService(
                backend,
                HttpxCallbackClient(client, SIGNER, FINGERPRINTER),
                RetryPolicy(),
                PgDeliveryAttemptLog(pool),
            )
            pgqueuer = PgQueuer.from_asyncpg_connection(listener)
            register_delivery_entrypoint(pgqueuer, backend, delivery)
            await pgqueuer.qm.run(
                mode=QueueExecutionMode.drain,
                dequeue_timeout=timedelta(milliseconds=100),
                log_aggregation_interval=timedelta(0),
            )

        delivered = await backend.get(job.tenant_id, job.id)
        assert delivered is not None
        assert delivered.status is JobStatus.delivered
        assert delivered.attempts == 1
        assert hits == ["https://customer.example/jobs"]
        async with pool.acquire() as connection:
            attempt_count = await connection.fetchval(
                """
                SELECT count(*)
                FROM stafett_delivery_attempts
                WHERE job_id = $1
                """,
                job.id,
            )
        assert attempt_count == 1


async def test_pgqueuer_cancel_removes_queued_job_before_delivery(dsn: str) -> None:
    hits: list[str] = []

    def callback(request: httpx2.Request) -> httpx2.Response:
        hits.append(str(request.url))
        return httpx2.Response(204)

    job = Job(
        tenant_id=TenantId("integration"),
        url="https://customer.example/cancel-me",
    )

    async with (
        open_pool(dsn, max_size=4) as pool,
        open_connection(dsn) as listener,
    ):
        backend = PgQueuerBackend(pool)
        await backend.enqueue(job)
        assert await backend.cancel(job.tenant_id, job.id) is True

        canceled = await backend.get(job.tenant_id, job.id)
        assert canceled is not None
        assert canceled.status is JobStatus.canceled

        async with httpx2.AsyncClient(
            transport=httpx2.MockTransport(callback)
        ) as client:
            delivery = DeliveryService(
                backend,
                HttpxCallbackClient(client, SIGNER, FINGERPRINTER),
                RetryPolicy(),
                PgDeliveryAttemptLog(pool),
            )
            pgqueuer = PgQueuer.from_asyncpg_connection(listener)
            register_delivery_entrypoint(pgqueuer, backend, delivery)
            await pgqueuer.qm.run(
                mode=QueueExecutionMode.drain,
                dequeue_timeout=timedelta(milliseconds=100),
                log_aggregation_interval=timedelta(0),
            )

        still = await backend.get(job.tenant_id, job.id)
        assert still is not None
        assert still.status is JobStatus.canceled
        assert hits == []


async def test_pgqueuer_retries_then_moves_job_to_dlq(dsn: str) -> None:
    hits = 0

    def callback(request: httpx2.Request) -> httpx2.Response:
        nonlocal hits
        hits += 1
        return httpx2.Response(503)

    job = Job(
        tenant_id=TenantId("integration"),
        url="https://customer.example/failing",
    )

    async with (
        open_pool(dsn, max_size=4) as pool,
        open_connection(dsn) as listener,
    ):
        backend = PgQueuerBackend(pool)
        await backend.enqueue(job)

        async with httpx2.AsyncClient(
            transport=httpx2.MockTransport(callback)
        ) as client:
            delivery = DeliveryService(
                backend,
                HttpxCallbackClient(client, SIGNER, FINGERPRINTER),
                RetryPolicy(
                    max_attempts=2,
                    initial_delay=timedelta(),
                    max_delay=timedelta(),
                ),
                PgDeliveryAttemptLog(pool),
            )
            pgqueuer = PgQueuer.from_asyncpg_connection(listener)
            register_delivery_entrypoint(pgqueuer, backend, delivery)
            await pgqueuer.qm.run(
                mode=QueueExecutionMode.drain,
                dequeue_timeout=timedelta(milliseconds=100),
                log_aggregation_interval=timedelta(0),
            )

        dead = await backend.get(job.tenant_id, job.id)
        assert dead is not None
        assert dead.status is JobStatus.dead
        assert dead.attempts == 2
        assert hits == 2
        async with pool.acquire() as connection:
            attempts = await connection.fetch(
                """
                SELECT attempt, disposition, status_code
                FROM stafett_delivery_attempts
                WHERE job_id = $1
                ORDER BY attempt
                """,
                job.id,
            )
        assert [tuple(row) for row in attempts] == [
            (1, "retry", 503),
            (2, "dead", 503),
        ]


async def test_job_hop_roundtrips_through_postgres(dsn: str) -> None:
    job = Job(
        tenant_id=TenantId("integration"),
        url="https://customer.example/jobs",
        hop=2,
    )
    async with open_pool(dsn, max_size=2) as pool:
        backend = PgQueuerBackend(pool)
        await backend.enqueue(job)
        stored = await backend.get(job.tenant_id, job.id)
    assert stored is not None
    assert stored.hop == 2
