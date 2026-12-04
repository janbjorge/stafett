"""Composition root: a process runs ``enqueue``, ``deliver``, or ``setup``."""

from __future__ import annotations

import asyncio
import logging
import signal
import sys
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import timedelta

import asyncpg
import httpx2
import uvicorn
from fastapi import FastAPI
from pgqueuer import AsyncpgPoolDriver, PgQueuer, Queries
from pgqueuer.adapters.drivers.asyncpg import AsyncpgDriver
from pgqueuer.metrics.fastapi import create_metrics_router

from stafett_worker.api import create_api
from stafett_worker.consumer import register_delivery
from stafett_worker.delivery import Deliverer
from stafett_worker.jobs import ENGINE, JobStore, engine_queries
from stafett_worker.policy import RetryPolicy
from stafett_worker.schema import require_setup, setup
from stafett_worker.settings import SetupSettings, WorkerSettings
from stafett_worker.signing import StandardWebhooksSigner

_log = logging.getLogger(__name__)

# LISTEN wakes the worker for a new job within milliseconds. A job no NOTIFY
# announces, such as a requeued replay, waits for this poll.
DEQUEUE_TIMEOUT = timedelta(seconds=5)

RETRY_INITIAL_DELAY = timedelta(seconds=1)
RETRY_BACKOFF_MULTIPLIER = 2.0
HOST = "0.0.0.0"
PORT = 8000
# A host that never completes a TCP/TLS handshake is dead, not slow.
CONNECT_TIMEOUT = timedelta(seconds=5)
RETRY_MAX_DELAY = timedelta(seconds=300)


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
            initial_delay=RETRY_INITIAL_DELAY,
            max_delay=RETRY_MAX_DELAY,
            multiplier=RETRY_BACKOFF_MULTIPLIER,
        ),
        deadline=timedelta(seconds=settings.delivery_timeout_seconds),
    )


def create_enqueue_app(settings: WorkerSettings) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with asyncpg.create_pool(str(settings.database_url), min_size=1) as pool:
            await require_setup(pool)
            app.state.store = JobStore(pool)
            queries = Queries(AsyncpgPoolDriver(pool), ENGINE)
            app.state.pgq_queries = queries
            # The router keeps the repository, so it exists only once the pool does.
            app.include_router(create_metrics_router(queries), include_in_schema=False)
            yield

    return create_api(lifespan)


class DeliveryConnectionLostError(Exception):
    """The deliver connection to Postgres closed while the worker ran."""


class DeliveryStoppedError(Exception):
    """The deliver loop stopped without a SIGTERM or SIGINT."""


async def run_deliver(settings: WorkerSettings) -> None:
    async with AsyncExitStack() as stack:
        connection = await asyncpg.connect(str(settings.database_url))
        stack.push_async_callback(connection.close)
        await require_setup(connection)
        client = await stack.enter_async_context(
            httpx2.AsyncClient(
                timeout=httpx2.Timeout(
                    settings.delivery_timeout_seconds,
                    connect=CONNECT_TIMEOUT.total_seconds(),
                )
            )
        )

        pgqueuer = PgQueuer(
            connection=AsyncpgDriver(connection),
            channel=ENGINE.channel,
            queries=engine_queries(connection),
        )
        register_delivery(pgqueuer, build_deliverer(settings, client))

        lost = False
        stop_asked = False

        def stop_requested() -> None:
            nonlocal stop_asked
            stop_asked = True
            pgqueuer.shutdown.set()

        def connection_lost(_: object) -> None:
            nonlocal lost
            lost = True
            pgqueuer.shutdown.set()

        connection.add_termination_listener(connection_lost)
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, stop_requested)
            stack.callback(loop.remove_signal_handler, sig)

        await pgqueuer.qm.run(
            dequeue_timeout=DEQUEUE_TIMEOUT,
            # Caps this process's picked jobs, so replicas add capacity.
            # pgqueuer requires the cap to be at least the batch size.
            max_concurrent_tasks=settings.concurrency,
            batch_size=settings.concurrency // 2,
            shutdown_on_listener_failure=True,
        )
        if lost:
            _log.error("database connection lost; exiting so the orchestrator restarts")
            raise DeliveryConnectionLostError("database connection lost")
        if not stop_asked:
            _log.error("delivery loop stopped without a signal; exiting")
            raise DeliveryStoppedError("delivery loop stopped")


USAGE = "usage: python -m stafett_worker.main {enqueue,deliver,setup}"


_STANDARD_ATTRS = frozenset(logging.makeLogRecord({}).__dict__) | {"message", "asctime"}


class _ExtraFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        line = super().format(record)
        extra = {k: v for k, v in record.__dict__.items() if k not in _STANDARD_ATTRS}
        return " ".join([line, *(f"{k}={v}" for k, v in extra.items())])


def configure_logging() -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(_ExtraFormatter(logging.BASIC_FORMAT))
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    # httpx2 logs every request URL at INFO.
    logging.getLogger("httpx2").setLevel(logging.WARNING)


def main() -> None:
    configure_logging()
    match sys.argv[1:]:
        case ["setup"]:
            asyncio.run(setup(str(SetupSettings().database_url)))  # type: ignore[call-arg]
        case ["enqueue"]:
            uvicorn.run(
                create_enqueue_app(WorkerSettings()),  # type: ignore[call-arg]
                host=HOST,
                port=PORT,
                # One connection pool per process: scale with replicas, not workers.
                workers=1,
            )
        case ["deliver"]:
            asyncio.run(run_deliver(WorkerSettings()))  # type: ignore[call-arg]
        case _:
            sys.exit(USAGE)


if __name__ == "__main__":
    main()
