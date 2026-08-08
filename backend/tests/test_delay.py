"""Delayed delivery: enqueue must not fire before execute_after."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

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
from stafett.adapters.queue import InMemoryBackend, InMemoryDeliveryLog, PollingWorker
from stafett.adapters.queue.pgqueuer_backend import PgQueuerBackend
from stafett.adapters.queue.pgqueuer_worker import register_delivery_entrypoint
from stafett.domain.jobs import (
    DeliveryService,
    EnqueueJob,
    Job,
    JobService,
    JobStatus,
    RetryPolicy,
    TenantId,
)

TENANT = TenantId("t1")
SIGNER = StandardWebhooksSigner.from_secret("whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw")
FINGERPRINTER = TenantFingerprint.from_secret("whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw")


async def test_memory_acquire_due_respects_execute_after() -> None:
    backend = InMemoryBackend()
    service = JobService(backend)
    job = await service.enqueue(
        TENANT,
        EnqueueJob(
            url="https://example.com/hook",
            delay_seconds=3600,
        ),
    )

    assert await backend.acquire_due(limit=10) == []

    stored = await backend.get(TENANT, job.id)
    assert stored is not None
    backend._jobs[job.id] = replace(  # noqa: SLF001
        stored,
        execute_after=datetime.now(UTC) - timedelta(seconds=1),
    )
    claimed = await backend.acquire_due(limit=10)
    assert [c.id for c in claimed] == [job.id]


async def test_pgqueuer_stores_future_execute_after_then_delivers(dsn: str) -> None:
    """Prove delay without draining an undued queue (drain waits forever).

    Assert the engine row is in the future, bump it due, then drain once.
    """
    hits: list[str] = []

    def callback(request: httpx2.Request) -> httpx2.Response:
        hits.append(str(request.url))
        return httpx2.Response(204)

    now = datetime.now(UTC)
    job = Job(
        tenant_id=TenantId("integration"),
        url="https://customer.example/delayed",
        execute_after=now + timedelta(hours=1),
    )

    async with (
        open_pool(dsn, max_size=4) as pool,
        open_connection(dsn) as listener,
    ):
        backend = PgQueuerBackend(pool)
        await backend.enqueue(job)

        async with pool.acquire() as connection:
            engine_eta = await connection.fetchval(
                """
                SELECT execute_after
                FROM pgqueuer
                WHERE payload = $1
                """,
                str(job.id).encode(),
            )
        assert engine_eta is not None
        assert engine_eta > now + timedelta(minutes=50)

        still_queued = await backend.get(job.tenant_id, job.id)
        assert still_queued is not None
        assert still_queued.status is JobStatus.queued

        async with pool.acquire() as connection:
            await connection.execute(
                """
                UPDATE pgqueuer
                SET execute_after = NOW() - interval '1 second'
                WHERE payload = $1
                """,
                str(job.id).encode(),
            )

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
        assert hits == ["https://customer.example/delayed"]


async def test_memory_worker_skips_future_jobs() -> None:
    backend = InMemoryBackend()
    attempt_log = InMemoryDeliveryLog()
    future = Job(
        tenant_id=TENANT,
        url="https://example.com/later",
        execute_after=datetime.now(UTC) + timedelta(hours=1),
    )
    await backend.enqueue(future)

    async with httpx2.AsyncClient(
        transport=httpx2.MockTransport(lambda r: httpx2.Response(200))
    ) as client:
        delivery = DeliveryService(
            backend,
            HttpxCallbackClient(client, SIGNER, FINGERPRINTER),
            RetryPolicy(),
            attempt_log,
        )
        assert await PollingWorker(backend, delivery).poll_once() == 0

    got = await backend.get(TENANT, future.id)
    assert got is not None
    assert got.status is JobStatus.queued
