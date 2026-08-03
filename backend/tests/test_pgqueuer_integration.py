from __future__ import annotations

import os
from datetime import timedelta

import httpx
import pytest
from pgqueuer import AsyncpgPoolDriver, PgQueuer, Queries
from pgqueuer.types import QueueExecutionMode

from stafett.adapters.http import HttpxCallbackClient
from stafett.adapters.persistence import open_connection, open_pool
from stafett.adapters.persistence.schema import install_jobs_schema
from stafett.adapters.queue.pgqueuer_backend import PgQueuerBackend
from stafett.adapters.queue.pgqueuer_worker import register_delivery_entrypoint
from stafett.domain.jobs import DeliveryService, Job, JobStatus, TenantId

DATABASE_URL = os.getenv("STAFETT_TEST_DATABASE_URL")


@pytest.mark.skipif(
    DATABASE_URL is None,
    reason="set STAFETT_TEST_DATABASE_URL to run the Postgres integration test",
)
async def test_pgqueuer_delivers_enqueued_job_and_updates_status() -> None:
    assert DATABASE_URL is not None
    hits: list[str] = []

    def callback(request: httpx.Request) -> httpx.Response:
        hits.append(str(request.url))
        return httpx.Response(204)

    job = Job(
        tenant_id=TenantId("integration"),
        callback_url="https://customer.example/jobs",
        payload={"order_id": "o-123"},
    )

    async with (
        open_pool(DATABASE_URL, max_size=4) as pool,
        open_connection(DATABASE_URL) as listener,
    ):
        queries = Queries(AsyncpgPoolDriver(pool))
        if not await queries.has_table(queries.qbe.settings.queue_table):
            await queries.install()
        await queries.clear_queue()
        await install_jobs_schema(DATABASE_URL)
        async with pool.acquire() as connection:
            await connection.execute("TRUNCATE stafett_jobs")

        backend = PgQueuerBackend(pool)
        await backend.enqueue(job)

        queued = await backend.get(job.tenant_id, job.id)
        assert queued is not None
        assert queued.status is JobStatus.queued

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(callback)
        ) as client:
            delivery = DeliveryService(backend, HttpxCallbackClient(client))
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
