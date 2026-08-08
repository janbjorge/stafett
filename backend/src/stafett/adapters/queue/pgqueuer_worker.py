"""Pgqueuer input adapter for callback delivery and schedule ticks."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import replace
from datetime import timedelta

import httpx2
from pgqueuer import Job as PgQueuerJob
from pgqueuer import PgQueuer, RetryRequested
from pgqueuer.models import Schedule as PgQueuerSchedule

from stafett.adapters.http import (
    HttpxCallbackClient,
    StandardWebhooksSigner,
    TenantFingerprint,
)
from stafett.adapters.persistence import (
    PgDeliveryAttemptLog,
    PgScheduleRepository,
    open_connection,
    open_pool,
)
from stafett.adapters.queue.pgqueuer_backend import (
    DELIVERY_ENTRYPOINT,
    PgQueuerBackend,
)
from stafett.config import get_settings
from stafett.domain.jobs.delivery import DeliveryDisposition, RetryPolicy
from stafett.domain.jobs.models import JobId, JobStatus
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
            raise ValueError("delivery job has no Stafett job id")

        try:
            job_id = JobId(uuid.UUID(engine_job.payload.decode()))
        except (UnicodeDecodeError, ValueError) as exc:
            raise ValueError("delivery job has an invalid Stafett job id") from exc

        job = await backend.get_by_id(job_id)
        if job is None:
            raise ValueError("delivery job references missing Stafett state")

        # pgqueuer counts attempts per queue entry, so a replayed job restarts
        # at 1. Adding the stored offset keeps attempt numbers monotonic across
        # replays; without it the upsert on (job_id, attempt) would overwrite
        # the original delivery history.
        outcome = await delivery.deliver(
            replace(
                job,
                status=JobStatus.delivering,
                attempts=job.attempt_offset + engine_job.attempts + 1,
            )
        )
        if outcome.disposition is DeliveryDisposition.retry:
            if outcome.retry_delay is None:
                raise RuntimeError("retry outcome has no delay")
            reason = outcome.error or f"HTTP {outcome.status_code}"
            raise RetryRequested(delay=outcome.retry_delay, reason=reason)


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
        # Same secret, separate HMAC domain (ADR 0034).
        fingerprinter = TenantFingerprint.from_secret(signing_secret)
        delivery = DeliveryService(
            backend,
            HttpxCallbackClient(client, signer, fingerprinter),
            policy,
            PgDeliveryAttemptLog(pool),
        )
        schedules = ScheduleService(
            PgScheduleRepository(pool),
            JobService(backend),
        )
        pgqueuer = PgQueuer.from_asyncpg_connection(listener)
        register_delivery_entrypoint(pgqueuer, backend, delivery)
        register_schedule_ticker(pgqueuer, schedules)
        yield pgqueuer
