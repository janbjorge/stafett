"""Postgres/pgqueuer output adapter."""

from __future__ import annotations

from datetime import timedelta
from typing import cast

import asyncpg
from pgqueuer import AsyncpgDriver, Queries
from pgqueuer.domain.settings import DBSettings
from pgqueuer.domain.types import JobId as EngineJobId
from pgqueuer.errors import DuplicateJobError

from stafett.adapters.persistence import JobQueries
from stafett.domain.jobs.errors import (
    DuplicateDedupeKeyError,
    JobNotFoundError,
    JobNotReplayableError,
)
from stafett.domain.jobs.models import Job, JobId, JobStatus, TenantId, utcnow
from stafett.domain.jobs.ports.output import QueueBackend

DELIVERY_ENTRYPOINT = "stafett.deliver"


class PgQueuerBackend(QueueBackend):
    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def enqueue(self, job: Job) -> None:
        delay = max(job.execute_after - utcnow(), timedelta())
        async with self._pool.acquire() as connection:
            async with connection.transaction():
                await JobQueries(connection).insert(job)
                # PoolConnectionProxy is fine at runtime; AsyncpgDriver's type
                # only accepts Connection.
                queries = Queries(AsyncpgDriver(cast(asyncpg.Connection, connection)))
                try:
                    await queries.enqueue(
                        DELIVERY_ENTRYPOINT,
                        str(job.id).encode(),
                        priority=job.priority,
                        execute_after=delay,
                        dedupe_key=job.engine_dedupe_key,
                    )
                except DuplicateJobError as exc:
                    raise DuplicateDedupeKeyError(job.engine_dedupe_key) from exc

    async def get(self, tenant_id: TenantId, job_id: JobId) -> Job | None:
        async with self._pool.acquire() as connection:
            return await JobQueries(connection).get(tenant_id, job_id)

    async def get_by_id(self, job_id: JobId) -> Job | None:
        async with self._pool.acquire() as connection:
            return await JobQueries(connection).get_by_id(job_id)

    async def acquire_due(self, *, limit: int) -> list[Job]:
        raise NotImplementedError("pgqueuer owns the production dequeue loop")

    async def complete(
        self,
        job_id: JobId,
        *,
        status: JobStatus,
        attempts: int,
    ) -> None:
        async with self._pool.acquire() as connection:
            await JobQueries(connection).complete(
                job_id,
                status=status,
                attempts=attempts,
            )

    async def requeue(self, job: Job) -> None:
        now = utcnow()
        async with self._pool.acquire() as connection:
            async with connection.transaction():
                queries = JobQueries(connection)
                if not await queries.requeue(job.id, execute_after=now):
                    raise JobNotReplayableError(job.id)

                # The original enqueue deduped on the bare job id (or a client
                # key). A replay is a deliberate second delivery of the same
                # job, so the key is qualified by the replay generation:
                # reusing the plain key would be swallowed as a duplicate.
                queries_engine = Queries(
                    AsyncpgDriver(cast(asyncpg.Connection, connection))
                )
                await queries_engine.enqueue(
                    DELIVERY_ENTRYPOINT,
                    str(job.id).encode(),
                    priority=job.priority,
                    execute_after=timedelta(),
                    dedupe_key=f"{job.id}:replay:{job.attempts}",
                )

    async def cancel(self, tenant_id: TenantId, job_id: JobId) -> bool:
        async with self._pool.acquire() as connection:
            async with connection.transaction():
                queries = JobQueries(connection)
                job = await queries.get(tenant_id, job_id)
                if job is None:
                    raise JobNotFoundError(job_id)
                if job.status is not JobStatus.queued:
                    return False

                engine = Queries(AsyncpgDriver(cast(asyncpg.Connection, connection)))
                queue_table = DBSettings().queue_table
                rows = await connection.fetch(
                    f"""
                    SELECT id
                    FROM {queue_table}
                    WHERE entrypoint = $1
                      AND status = 'queued'
                      AND payload = $2
                    """,
                    DELIVERY_ENTRYPOINT,
                    str(job.id).encode(),
                )
                if rows:
                    await engine.mark_job_as_cancelled(
                        [EngineJobId(row["id"]) for row in rows]
                    )

                return await queries.cancel_if_queued(tenant_id, job_id)
