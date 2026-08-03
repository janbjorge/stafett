"""Pgqueuer input adapter for callback delivery."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import replace

import httpx
from pgqueuer import Job as PgQueuerJob
from pgqueuer import PgQueuer

from stafett.adapters.http import HttpxCallbackClient
from stafett.adapters.persistence import open_connection, open_pool
from stafett.adapters.queue.pgqueuer_backend import (
    DELIVERY_ENTRYPOINT,
    PgQueuerBackend,
)
from stafett.config import get_settings
from stafett.domain.jobs.models import JobId, JobStatus
from stafett.domain.jobs.ports.input import DeliveryServicePort
from stafett.domain.jobs.service import DeliveryService


def register_delivery_entrypoint(
    pgqueuer: PgQueuer,
    backend: PgQueuerBackend,
    delivery: DeliveryServicePort,
) -> None:
    @pgqueuer.entrypoint(DELIVERY_ENTRYPOINT, on_failure="hold")
    async def deliver_job(engine_job: PgQueuerJob) -> None:
        if engine_job.payload is None:
            raise ValueError("delivery job has no Stafett job id")

        try:
            job_id = JobId(uuid.UUID(engine_job.payload.decode()))
        except (UnicodeDecodeError, ValueError) as exc:
            raise ValueError("delivery job has an invalid Stafett job id") from exc

        job = await backend.get_by_id(job_id)
        if job is None:
            raise ValueError("delivery job references missing Stafett state")

        await delivery.deliver(
            replace(
                job,
                status=JobStatus.delivering,
                attempts=engine_job.attempts + 1,
            )
        )


@asynccontextmanager
async def worker_factory() -> AsyncIterator[PgQueuer]:
    settings = get_settings()
    async with AsyncExitStack() as stack:
        pool = await stack.enter_async_context(open_pool(str(settings.database_url)))
        listener = await stack.enter_async_context(
            open_connection(settings.listener_dsn)
        )
        client = await stack.enter_async_context(
            httpx.AsyncClient(
                timeout=httpx.Timeout(
                    settings.delivery_timeout_seconds,
                    connect=settings.delivery_connect_timeout_seconds,
                )
            )
        )

        backend = PgQueuerBackend(pool)
        delivery = DeliveryService(backend, HttpxCallbackClient(client))
        pgqueuer = PgQueuer.from_asyncpg_connection(listener)
        register_delivery_entrypoint(pgqueuer, backend, delivery)
        yield pgqueuer
