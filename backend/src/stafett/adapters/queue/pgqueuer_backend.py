"""Postgres/pgqueuer output adapter.

The engine owns the queue: status, attempts, priority, execute_after, dedupe
key, and the request itself. This adapter owns the ledger row that says which
tenant a job belongs to and where it was going, and it maps between the two.
"""

from __future__ import annotations

from datetime import timedelta
from typing import cast

import asyncpg
from pgqueuer import AsyncpgDriver, Queries
from pgqueuer.domain.types import JobId as EngineJobId
from pgqueuer.errors import DuplicateJobError

from stafett.adapters.persistence import JobQueries
from stafett.adapters.queue.envelope import DeliveryEnvelope
from stafett.domain.jobs.delivery import DeliveryOutcome
from stafett.domain.jobs.errors import (
    DuplicateDedupeKeyError,
    JobNotFoundError,
    JobNotReplayableError,
)
from stafett.domain.jobs.models import Job, JobId, JobStatus, TenantId, utcnow
from stafett.domain.jobs.ports.output import QueueBackend
from stafett.domain.jobs.views import JobState

DELIVERY_ENTRYPOINT = "stafett.deliver"


class PgQueuerBackend(QueueBackend):
    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def enqueue(self, job: Job) -> None:
        delay = max(job.execute_after - utcnow(), timedelta())
        async with self._pool.acquire() as connection:
            async with connection.transaction():
                try:
                    engine_ids = await _engine(connection).enqueue(
                        DELIVERY_ENTRYPOINT,
                        DeliveryEnvelope.from_job(job).encode(),
                        priority=job.priority,
                        execute_after=delay,
                        dedupe_key=job.engine_dedupe_key,
                    )
                except DuplicateJobError as exc:
                    raise DuplicateDedupeKeyError(job.engine_dedupe_key) from exc

                engine_id = engine_ids[0]
                if engine_id is None:  # pragma: no cover - on_conflict is "raise"
                    raise DuplicateDedupeKeyError(job.engine_dedupe_key)
                await JobQueries(connection).insert(job, engine_job_id=int(engine_id))

    async def get(self, tenant_id: TenantId, job_id: JobId) -> JobState | None:
        async with self._pool.acquire() as connection:
            return await JobQueries(connection).get(tenant_id, job_id)

    async def get_by_id(self, job_id: JobId) -> JobState | None:
        async with self._pool.acquire() as connection:
            return await JobQueries(connection).get_by_id(job_id)

    async def get_by_engine_id(self, engine_job_id: int) -> JobState | None:
        async with self._pool.acquire() as connection:
            return await JobQueries(connection).get_by_engine_id(engine_job_id)

    async def acquire_due(self, *, limit: int) -> list[Job]:
        raise NotImplementedError("pgqueuer owns the production dequeue loop")

    async def record_attempt(
        self, job: Job, *, status: JobStatus, outcome: DeliveryOutcome
    ) -> None:
        # ``status`` is the engine's to apply: the handler's return or its raise
        # is what moves the job. Only the attempt's HTTP facts are ours.
        async with self._pool.acquire() as connection:
            await JobQueries(connection).record_attempt(job.id, outcome)

    async def requeue(self, job_id: JobId) -> None:
        async with self._pool.acquire() as connection:
            async with connection.transaction():
                queries = JobQueries(connection)
                engine_id = await queries.engine_id(job_id)
                if engine_id is None:
                    raise JobNotFoundError(job_id)

                # Locked and re-checked here rather than trusting the caller's
                # read: two operators replaying the same DLQ page must not both
                # get a delivery. Held jobs are the only replayable ones, and
                # requeue_jobs would happily reset a job already flying again.
                held = await connection.fetchval(
                    """
                    SELECT true
                    FROM pgqueuer
                    WHERE id = $1 AND status = 'failed'
                    FOR UPDATE
                    """,
                    engine_id,
                )
                if not held:
                    raise JobNotReplayableError(job_id)

                await _engine(connection).requeue_jobs([EngineJobId(engine_id)])
                await queries.touch(job_id)

    async def cancel(self, tenant_id: TenantId, job_id: JobId) -> bool:
        async with self._pool.acquire() as connection:
            async with connection.transaction():
                queries = JobQueries(connection)
                state = await queries.get(tenant_id, job_id)
                if state is None:
                    raise JobNotFoundError(job_id)
                if state.status is not JobStatus.queued:
                    return False

                engine_id = await queries.engine_id(job_id)
                if engine_id is None:  # pragma: no cover - the ledger row exists
                    raise JobNotFoundError(job_id)

                await _engine(connection).mark_job_as_cancelled(
                    [EngineJobId(engine_id)]
                )
                # The engine's write is invisible to the ledger's trigger, so
                # the change feed has to be woken by hand.
                await queries.touch(job_id)
                return True


def _engine(connection: asyncpg.pool.PoolConnectionProxy) -> Queries:
    # PoolConnectionProxy is fine at runtime; AsyncpgDriver's type only accepts
    # Connection.
    return Queries(AsyncpgDriver(cast("asyncpg.Connection", connection)))
