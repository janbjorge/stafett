"""Jobs in the customer's database, through pgqueuer's own queries (ADR 0004).

Stafett owns no job state: the engine row and its append-only log are the
job. Status is derived at read time; nothing here restates it.

Connections handed to pgqueuer carry no JSON codec. pgqueuer passes JSON to
asyncpg already encoded as text, and a jsonb codec would encode it again,
storing the headers column as a JSON string that ``pgq failed`` cannot read.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import NewType, cast

import asyncpg
from pgqueuer import Queries
from pgqueuer.adapters.drivers.asyncpg import AsyncpgDriver
from pgqueuer.adapters.persistence import qb
from pgqueuer.domain.settings import DBSettings
from pgqueuer.domain.types import Channel
from pgqueuer.domain.types import JobId as EngineJobId
from pgqueuer.errors import DuplicateJobError

from stafett_worker.envelope import DeliveryEnvelope

DELIVERY_ENTRYPOINT = "stafett.deliver"

# Set explicitly, never from PGQUEUER_* in the environment: a customer's own
# pgqueuer may be configured there, and the channel is database-global.
ENGINE = DBSettings(db_schema="stafett", channel=Channel("stafett_ch_pgqueuer"))

JobId = NewType("JobId", int)


class JobStatus(enum.StrEnum):
    queued = "queued"
    delivering = "delivering"
    retrying = "retrying"
    delivered = "delivered"
    dead = "dead"
    canceled = "canceled"


@dataclass(frozen=True, slots=True)
class JobState:
    id: JobId
    status: JobStatus
    # Across the job's whole life, replays included. Counted from the
    # append-only log, so it only climbs (ADR 0003).
    attempts: int
    created_at: datetime


class DuplicateDedupeKeyError(Exception):
    def __init__(self, dedupe_key: str) -> None:
        super().__init__(f"dedupe key {dedupe_key!r} is already active")
        self.dedupe_key = dedupe_key


class JobNotFoundError(Exception):
    def __init__(self, job_id: JobId) -> None:
        super().__init__(f"job {job_id} not found")
        self.job_id = job_id


def engine_queries(
    connection: asyncpg.Connection | asyncpg.pool.PoolConnectionProxy,
) -> Queries:
    # A pool proxy behaves as a Connection at runtime; the driver's type only
    # names Connection.
    driver = AsyncpgDriver(cast(asyncpg.Connection, connection))
    return Queries(
        driver,
        qbe=qb.QueryBuilderEnvironment(ENGINE),
        qbq=qb.QueryQueueBuilder(ENGINE),
        qbs=qb.QuerySchedulerBuilder(ENGINE),
    )


@dataclass(frozen=True, slots=True)
class JobStore:
    pool: asyncpg.Pool

    async def enqueue(
        self,
        envelope: DeliveryEnvelope,
        *,
        delay: timedelta,
        dedupe_key: str | None,
    ) -> JobId:
        """Write the queue row and its ``queued`` log row, and commit.

        Returns only after the commit, so the caller can answer ``202``.
        """
        async with self.pool.acquire() as connection, connection.transaction():
            try:
                [engine_id] = await engine_queries(connection).enqueue(
                    DELIVERY_ENTRYPOINT,
                    envelope.encode(),
                    execute_after=delay,
                    dedupe_key=dedupe_key,
                    on_conflict="raise",
                )
            except DuplicateJobError as exc:
                raise DuplicateDedupeKeyError(dedupe_key or "") from exc
        return JobId(int(engine_id))

    async def get(self, job_id: JobId) -> JobState:
        async with self.pool.acquire() as connection:
            row = await connection.fetchrow(
                """
                SELECT
                    q.status::TEXT AS queue_status,
                    COALESCE(q.created, logged.first_at) AS created_at,
                    newest.status::TEXT AS newest_status,
                    logged.attempts
                FROM (SELECT $1::BIGINT AS id) AS job
                LEFT JOIN stafett.pgqueuer AS q ON q.id = job.id
                LEFT JOIN LATERAL (
                    SELECT l.status
                    FROM stafett.pgqueuer_log AS l
                    WHERE l.job_id = job.id
                    ORDER BY l.created DESC, l.id DESC
                    LIMIT 1
                ) AS newest ON TRUE
                CROSS JOIN LATERAL (
                    SELECT
                        min(l.created) AS first_at,
                        count(*) FILTER (
                            WHERE l.status IN ('successful', 'exception', 'failed')
                            OR (l.status = 'queued' AND l.traceback IS NOT NULL)
                        ) AS attempts
                    FROM stafett.pgqueuer_log AS l
                    WHERE l.job_id = job.id
                ) AS logged
                """,
                job_id,
            )
        if row is None or (
            row["queue_status"] is None and row["newest_status"] is None
        ):
            raise JobNotFoundError(job_id)
        return JobState(
            id=job_id,
            status=_derive_status(
                row["queue_status"], row["newest_status"], row["attempts"]
            ),
            attempts=row["attempts"],
            created_at=row["created_at"],
        )

    async def cancel(self, job_id: JobId) -> bool:
        """Cancel a job that has not started. ``False`` once delivery started."""
        async with self.pool.acquire() as connection, connection.transaction():
            status = await connection.fetchval(
                """
                SELECT status::TEXT FROM stafett.pgqueuer WHERE id = $1 FOR UPDATE
                """,
                job_id,
            )
            if status is None:
                await self._require_logged(connection, job_id)
                return False
            if status != "queued":
                return False
            await engine_queries(connection).mark_job_as_cancelled(
                [EngineJobId(job_id)]
            )
            return True

    async def _require_logged(
        self, connection: asyncpg.pool.PoolConnectionProxy, job_id: JobId
    ) -> None:
        logged = await connection.fetchval(
            """
            SELECT true FROM stafett.pgqueuer_log WHERE job_id = $1 LIMIT 1
            """,
            job_id,
        )
        if not logged:
            raise JobNotFoundError(job_id)


def _derive_status(
    queue_status: str | None, newest_status: str | None, attempts: int
) -> JobStatus:
    """The model doc's lifecycle table: a live queue row wins, then the log."""
    match queue_status:
        case "picked":
            return JobStatus.delivering
        case "failed":
            return JobStatus.dead
        case "queued":
            return JobStatus.retrying if attempts > 0 else JobStatus.queued
    match newest_status:
        case "successful":
            return JobStatus.delivered
        case "exception" | "failed":
            return JobStatus.dead
        case "canceled" | "deleted":
            return JobStatus.canceled
    return JobStatus.queued
