"""Composition root: a process is either the API or the delivery worker."""

from __future__ import annotations

import asyncio
import logging
import sys
from collections.abc import AsyncIterator, Coroutine
from contextlib import AsyncExitStack, asynccontextmanager, suppress
from datetime import timedelta

import asyncpg
import httpx2
import uvicorn
from fastapi import FastAPI
from pgqueuer import PgQueuer
from pgqueuer.adapters.drivers.asyncpg import AsyncpgDriver

from stafett_worker.api import create_api
from stafett_worker.consumer import register_delivery
from stafett_worker.delivery import Deliverer
from stafett_worker.jobs import ENGINE, JobStore, engine_queries
from stafett_worker.licensing import (
    InvalidLicenseError,
    TrustedKeys,
    bundled_keys,
    verify_license,
)
from stafett_worker.policy import RetryPolicy
from stafett_worker.report import Reporter
from stafett_worker.schema import require_setup, setup
from stafett_worker.settings import Role, SetupSettings, WorkerSettings
from stafett_worker.signing import StandardWebhooksSigner
from stafett_worker.usage import FLUSH_INTERVAL, Heartbeat, UsageMeter, keep_house

# LISTEN wakes the worker for a new job within milliseconds. A job no NOTIFY
# announces, such as a requeued replay, waits for this poll.
DEQUEUE_TIMEOUT = timedelta(seconds=5)
# Its own client, so a slow portal never holds a delivery connection.
REPORT_TIMEOUT = httpx2.Timeout(30.0, connect=5.0)


async def in_background(
    stack: AsyncExitStack, work: Coroutine[object, object, None]
) -> None:
    task = asyncio.create_task(work)

    async def stop() -> None:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task

    stack.push_async_callback(stop)


def build_deliverer(settings: WorkerSettings, client: httpx2.AsyncClient) -> Deliverer:
    return Deliverer(
        client=client,
        signer=StandardWebhooksSigner.from_secret(
            settings.worker_signing_secret().get_secret_value()
        ),
        policy=RetryPolicy(
            max_attempts=settings.max_delivery_attempts,
            initial_delay=timedelta(seconds=settings.retry_initial_delay_seconds),
            max_delay=timedelta(seconds=settings.retry_max_delay_seconds),
            multiplier=settings.retry_backoff_multiplier,
        ),
        block_private_urls=settings.block_private_urls,
    )


def create_api_app(settings: WorkerSettings, flush_interval: timedelta) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with AsyncExitStack() as stack:
            pool = await stack.enter_async_context(
                asyncpg.create_pool(str(settings.database_url), min_size=1)
            )
            await require_setup(pool)
            app.state.store = JobStore(pool)
            await in_background(
                stack, keep_house(pool, Heartbeat(Role.api), None, flush_interval)
            )
            yield

    return create_api(lifespan)


def create_worker_app(settings: WorkerSettings, flush_interval: timedelta) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with AsyncExitStack() as stack:
            connection = await asyncpg.connect(str(settings.database_url))
            stack.push_async_callback(connection.close)
            await require_setup(connection)
            # Metering and reporting, off pgqueuer's connection.
            pool = await stack.enter_async_context(
                asyncpg.create_pool(str(settings.database_url), min_size=1, max_size=2)
            )
            report_client = await stack.enter_async_context(
                httpx2.AsyncClient(timeout=REPORT_TIMEOUT)
            )
            client = await stack.enter_async_context(
                httpx2.AsyncClient(
                    timeout=httpx2.Timeout(
                        settings.delivery_timeout_seconds,
                        connect=settings.delivery_connect_timeout_seconds,
                    )
                )
            )

            pgqueuer = PgQueuer(
                connection=AsyncpgDriver(connection),
                channel=ENGINE.channel,
                queries=engine_queries(connection),
            )
            meter = UsageMeter()
            register_delivery(pgqueuer, build_deliverer(settings, client), meter)
            # Stopped after the consumer below, so the last attempts are flushed.
            await in_background(
                stack, keep_house(pool, Heartbeat(Role.worker), meter, flush_interval)
            )
            reporter = Reporter(
                pool,
                report_client,
                url=settings.report_url,
                license_key=settings.required_license_key(),
            )
            await in_background(
                stack,
                reporter.run(timedelta(seconds=settings.report_interval_seconds)),
            )

            consumer = asyncio.create_task(
                pgqueuer.qm.run(
                    dequeue_timeout=DEQUEUE_TIMEOUT,
                    # Caps this process's picked jobs, so replicas add capacity.
                    # pgqueuer requires the cap to be at least twice the batch.
                    max_concurrent_tasks=settings.concurrency,
                    batch_size=settings.concurrency // 2,
                )
            )
            # /healthz reports a dead consumer, so the orchestrator restarts
            # a process that still answers HTTP but no longer delivers.
            app.state.consumer = consumer

            try:
                yield
            finally:
                pgqueuer.shutdown.set()
                await consumer

    # The worker serves only /healthz, for its liveness probe.
    return create_api(lifespan, serve_jobs=False)


def create_app(
    settings: WorkerSettings,
    *,
    trusted_keys: TrustedKeys | None = None,
    flush_interval: timedelta = FLUSH_INTERVAL,
) -> FastAPI:
    # The one hard gate (ADR 0002), offline, before either role starts.
    verify_license(
        settings.license_key.get_secret_value() if settings.license_key else None,
        bundled_keys() if trusted_keys is None else trusted_keys,
    )
    match settings.role:
        case Role.api:
            return create_api_app(settings, flush_interval)
        case Role.worker:
            return create_worker_app(settings, flush_interval)


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    if sys.argv[1:] == ["setup"]:
        asyncio.run(setup(str(SetupSettings().database_url)))  # type: ignore[call-arg]
        return
    settings = WorkerSettings()  # type: ignore[call-arg]
    try:
        app = create_app(settings)
    except InvalidLicenseError as exc:
        sys.exit(f"stafett-worker: {exc}")
    uvicorn.run(
        app,
        host=settings.host,
        port=settings.port,
        # Scale with replicas, not uvicorn workers: one consumer per process.
        workers=1,
    )


if __name__ == "__main__":
    main()
