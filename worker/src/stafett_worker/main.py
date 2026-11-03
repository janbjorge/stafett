"""Composition root: a process runs ``enqueue``, ``deliver``, or ``setup``."""

from __future__ import annotations

import asyncio
import logging
import sys
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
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
from stafett_worker.policy import RetryPolicy
from stafett_worker.schema import require_setup, setup
from stafett_worker.settings import Role, SetupSettings, WorkerSettings
from stafett_worker.signing import StandardWebhooksSigner

_log = logging.getLogger(__name__)

# LISTEN wakes the worker for a new job within milliseconds. A job no NOTIFY
# announces, such as a requeued replay, waits for this poll.
DEQUEUE_TIMEOUT = timedelta(seconds=5)


def build_deliverer(settings: WorkerSettings, client: httpx2.AsyncClient) -> Deliverer:
    secret = settings.signing_secret
    if secret is None:
        _log.info("signing off: STAFETT_SIGNING_SECRET is not set")
    return Deliverer(
        client=client,
        signer=(
            None
            if secret is None
            else StandardWebhooksSigner.from_secret(secret.get_secret_value())
        ),
        policy=RetryPolicy(
            max_attempts=settings.max_delivery_attempts,
            initial_delay=timedelta(seconds=settings.retry_initial_delay_seconds),
            max_delay=timedelta(seconds=settings.retry_max_delay_seconds),
            multiplier=settings.retry_backoff_multiplier,
        ),
        block_private_urls=settings.block_private_urls,
    )


def create_enqueue_app(settings: WorkerSettings) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with asyncpg.create_pool(str(settings.database_url), min_size=1) as pool:
            await require_setup(pool)
            app.state.store = JobStore(pool)
            yield

    return create_api(lifespan)


def create_deliver_app(settings: WorkerSettings) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with AsyncExitStack() as stack:
            connection = await asyncpg.connect(str(settings.database_url))
            stack.push_async_callback(connection.close)
            await require_setup(connection)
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
            register_delivery(pgqueuer, build_deliverer(settings, client))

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

    # Delivery serves only /healthz, for its liveness probe.
    return create_api(lifespan, serve_jobs=False)


def create_app(role: Role, settings: WorkerSettings) -> FastAPI:
    match role:
        case Role.enqueue:
            return create_enqueue_app(settings)
        case Role.deliver:
            return create_deliver_app(settings)


USAGE = "usage: python -m stafett_worker.main {enqueue,deliver,setup}"


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    match sys.argv[1:]:
        case ["setup"]:
            asyncio.run(setup(str(SetupSettings().database_url)))  # type: ignore[call-arg]
            return
        case [role] if role in Role:
            pass
        case _:
            sys.exit(USAGE)
    settings = WorkerSettings()  # type: ignore[call-arg]
    uvicorn.run(
        create_app(Role(role), settings),
        host=settings.host,
        port=settings.port,
        # Scale with replicas, not uvicorn workers: one consumer per process.
        workers=1,
    )


if __name__ == "__main__":
    main()
