from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import timedelta

import httpx2
from pgqueuer import Job as PgQueuerJob
from pgqueuer import PgQueuer, RetryRequested
from pgqueuer.models import Schedule as PgQueuerSchedule

from stafett.adapters.http import (
    HttpxCallbackClient,
    StandardWebhooksSigner,
)
from stafett.adapters.observability import (
    WORKER_SERVICE_NAME,
    configure_observability,
)
from stafett.adapters.persistence import (
    PgBillingRepository,
    PgScheduleRepository,
    open_connection,
    open_pool,
)
from stafett.adapters.queue.envelope import DeliveryEnvelope
from stafett.adapters.queue.pgqueuer_backend import (
    DELIVERY_ENTRYPOINT,
    PgQueuerBackend,
)
from stafett.config import get_settings
from stafett.domain.jobs.delivery import DeliveryDisposition, RetryPolicy
from stafett.domain.jobs.errors import DeliveryExhaustedError
from stafett.domain.jobs.models import Job, JobStatus
from stafett.domain.jobs.ports.input import DeliveryServicePort
from stafett.domain.jobs.service import DeliveryService, JobService
from stafett.domain.schedules.ports import ScheduleServicePort
from stafett.domain.schedules.service import ScheduleService

SCHEDULE_TICK_ENTRYPOINT = "stafett.tick_schedules"


def register_delivery_entrypoint(
    pgqueuer: PgQueuer,
    backend: PgQueuerBackend,
    delivery: DeliveryServicePort,
) -> None:
    @pgqueuer.entrypoint(DELIVERY_ENTRYPOINT, on_failure="hold")
    async def deliver_job(engine_job: PgQueuerJob) -> None:
        if engine_job.payload is None:
            raise ValueError("delivery job has no request envelope")

        envelope = DeliveryEnvelope.decode(engine_job.payload)
        state = await backend.get_by_engine_id(engine_job.id)
        if state is None:
            raise ValueError("delivery job references missing Stafett state")

        outcome = await delivery.deliver(
            Job(
                id=state.id,
                tenant_id=state.tenant_id,
                url=envelope.url,
                payload=envelope.payload,
                headers=envelope.headers,
                hop=envelope.hop,
                status=JobStatus.delivering,
                created_at=state.created_at,
                # Cumulative across replays, counted from the append-only log,
                # plus the attempt about to happen.
                attempts=state.attempts + 1,
                # The engine's own counter, which requeue resets: a replayed job
                # gets a fresh retry budget. 1-based, so this is the attempt's
                # number within the current delivery cycle.
                cycle_attempts=engine_job.attempts + 1,
            )
        )
        reason = outcome.error or f"HTTP {outcome.status_code}"
        if outcome.disposition is DeliveryDisposition.retry:
            if outcome.retry_delay is None:
                raise RuntimeError("retry outcome has no delay")
            raise RetryRequested(delay=outcome.retry_delay, reason=reason)
        if outcome.disposition is DeliveryDisposition.dead:
            # The engine decides what a job is now, so a dead delivery has to
            # leave as an exception. Returning would be logged as a success and
            # the job would vanish from the DLQ.
            raise DeliveryExhaustedError(reason)


def register_schedule_ticker(
    pgqueuer: PgQueuer,
    schedules: ScheduleServicePort,
) -> None:
    """Register the minute ticker that turns due schedules into jobs (ADR 0027)."""

    @pgqueuer.schedule(SCHEDULE_TICK_ENTRYPOINT, "* * * * *")
    async def tick_schedules(_schedule: PgQueuerSchedule) -> None:
        await schedules.tick()


@asynccontextmanager
async def worker_factory() -> AsyncIterator[PgQueuer]:
    settings = get_settings()
    # Before the pool and the delivery client exist: instrumentation patches
    # the classes, and the tracer has to be installed before the first dequeue
    # for a delivery to land under the enqueue that caused it (ADR 0044).
    configure_observability(service_name=WORKER_SERVICE_NAME)
    async with AsyncExitStack() as stack:
        pool = await stack.enter_async_context(open_pool(str(settings.database_url)))
        listener = await stack.enter_async_context(
            open_connection(settings.listener_dsn)
        )
        client = await stack.enter_async_context(
            httpx2.AsyncClient(
                timeout=httpx2.Timeout(
                    settings.delivery_timeout_seconds,
                    connect=settings.delivery_connect_timeout_seconds,
                )
            )
        )

        backend = PgQueuerBackend(pool)
        policy = RetryPolicy(
            max_attempts=settings.max_delivery_attempts,
            initial_delay=timedelta(seconds=settings.retry_initial_delay_seconds),
            max_delay=timedelta(seconds=settings.retry_max_delay_seconds),
            multiplier=settings.retry_backoff_multiplier,
        )
        signing_secret = settings.signing_secret.get_secret_value()
        signer = StandardWebhooksSigner.from_secret(signing_secret)
        delivery = DeliveryService(
            backend,
            HttpxCallbackClient(client, signer),
            policy,
            # The worker is where attempts happen, so it is where the meter is
            # written (ADR 0039). The API process only ever reads it.
            meter=PgBillingRepository(pool),
        )
        schedules = ScheduleService(
            PgScheduleRepository(pool),
            JobService(backend),
        )
        pgqueuer = PgQueuer.from_asyncpg_connection(listener)
        register_delivery_entrypoint(pgqueuer, backend, delivery)
        register_schedule_ticker(pgqueuer, schedules)
        yield pgqueuer
