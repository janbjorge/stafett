"""Postgres queries for the Stafett job ledger.

The ledger holds ownership, not queue state: pgqueuer owns status, attempts,
priority, execute_after, dedupe_key, and the request itself. Reads therefore go
through ``stafett_job_state``, the view that joins a ledger row to whatever the
engine still knows about it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import asyncpg

from stafett.domain.jobs.delivery import DeliveryOutcome
from stafett.domain.jobs.models import Job, JobId, JobStatus, TenantId
from stafett.domain.jobs.views import JobState


class SupportsJobSql(Protocol):
    async def execute(self, query: str, *args: object) -> object: ...

    async def fetchrow(self, query: str, *args: object) -> asyncpg.Record | None: ...

    async def fetchval(self, query: str, *args: object) -> object: ...


@dataclass(frozen=True, slots=True)
class JobQueries:
    connection: SupportsJobSql

    async def insert(self, job: Job, *, engine_job_id: int) -> None:
        await self.connection.execute(
            """
            INSERT INTO stafett_jobs (
                id, engine_job_id, tenant_id, url, created_at
            )
            VALUES ($1, $2, $3, $4, $5)
            """,
            job.id,
            engine_job_id,
            str(job.tenant_id),
            job.url,
            job.created_at,
        )

    async def get(self, tenant_id: TenantId, job_id: JobId) -> JobState | None:
        row = await self.connection.fetchrow(
            """
            SELECT *
            FROM stafett_job_state
            WHERE tenant_id = $1 AND id = $2
            """,
            str(tenant_id),
            job_id,
        )
        return None if row is None else _state_from_record(row)

    async def get_by_id(self, job_id: JobId) -> JobState | None:
        row = await self.connection.fetchrow(
            """
            SELECT * FROM stafett_job_state WHERE id = $1
            """,
            job_id,
        )
        return None if row is None else _state_from_record(row)

    async def get_by_engine_id(self, engine_job_id: int) -> JobState | None:
        """The job the engine is running, looked up from its own id."""
        row = await self.connection.fetchrow(
            """
            SELECT * FROM stafett_job_state WHERE engine_job_id = $1
            """,
            engine_job_id,
        )
        return None if row is None else _state_from_record(row)

    async def engine_id(self, job_id: JobId) -> int | None:
        """The pgqueuer job id behind a Stafett job id."""
        engine_id = await self.connection.fetchval(
            """
            SELECT engine_job_id FROM stafett_jobs WHERE id = $1
            """,
            job_id,
        )
        return engine_id if isinstance(engine_id, int) else None

    async def record_attempt(self, job_id: JobId, outcome: DeliveryOutcome) -> None:
        """Store the attempt's HTTP facts and wake the change feed.

        Only the latest attempt is kept: pgqueuer_log has a row per attempt, but
        its success rows carry no context we can write into, so the code and
        latency of a delivered attempt have nowhere else to live.
        """
        await self.connection.execute(
            """
            UPDATE stafett_jobs
            SET last_status_code = $2, last_latency_ms = $3
            WHERE id = $1
            """,
            job_id,
            outcome.status_code,
            outcome.latency_ms,
        )

    async def touch(self, job_id: JobId) -> None:
        """Bump ``updated_at`` so a transition the engine owns reaches the feed."""
        await self.connection.execute(
            """
            UPDATE stafett_jobs SET updated_at = now() WHERE id = $1
            """,
            job_id,
        )


def _state_from_record(row: asyncpg.Record) -> JobState:
    return JobState(
        id=JobId(row["id"]),
        tenant_id=TenantId(row["tenant_id"]),
        url=row["url"],
        status=JobStatus(row["status"]),
        attempts=row["attempts"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        last_status_code=row["last_status_code"],
        last_latency_ms=row["last_latency_ms"],
    )
