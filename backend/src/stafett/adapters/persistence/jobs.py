"""Postgres queries for Stafett-owned job state."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

import asyncpg

from stafett.domain.jobs.models import Job, JobId, JobStatus, TenantId


class SupportsJobSql(Protocol):
    async def execute(self, query: str, *args: object) -> object: ...

    async def fetchrow(self, query: str, *args: object) -> asyncpg.Record | None: ...


@dataclass(frozen=True, slots=True)
class JobQueries:
    connection: SupportsJobSql

    async def insert(self, job: Job) -> None:
        await self.connection.execute(
            """
            INSERT INTO stafett_jobs (
                id, tenant_id, url, payload, headers, status,
                attempts, created_at, execute_after, priority, dedupe_key, hop
            )
            VALUES (
                $1, $2, $3, $4::jsonb, $5::jsonb, $6, $7, $8, $9, $10, $11, $12
            )
            """,
            job.id,
            str(job.tenant_id),
            job.url,
            job.payload,
            dict(job.headers),
            job.status.value,
            job.attempts,
            job.created_at,
            job.execute_after,
            job.priority,
            job.dedupe_key,
            job.hop,
        )

    async def get(self, tenant_id: TenantId, job_id: JobId) -> Job | None:
        row = await self.connection.fetchrow(
            """
            SELECT *
            FROM stafett_jobs
            WHERE tenant_id = $1 AND id = $2
            """,
            str(tenant_id),
            job_id,
        )
        return None if row is None else _job_from_record(row)

    async def get_by_id(self, job_id: JobId) -> Job | None:
        row = await self.connection.fetchrow(
            "SELECT * FROM stafett_jobs WHERE id = $1",
            job_id,
        )
        return None if row is None else _job_from_record(row)

    async def complete(
        self,
        job_id: JobId,
        *,
        status: JobStatus,
        attempts: int,
    ) -> None:
        await self.connection.execute(
            """
            UPDATE stafett_jobs
            SET status = $2, attempts = $3
            WHERE id = $1
            """,
            job_id,
            status.value,
            attempts,
        )

    async def requeue(self, job_id: JobId, *, execute_after: datetime) -> bool:
        """Return a dead job to the queue, preserving its attempt history.

        ``attempt_offset`` is advanced to the attempts already spent so the next
        delivery cycle continues numbering instead of overwriting the existing
        rows in ``stafett_delivery_attempts``.

        Guarded on ``status = 'dead'`` so a double-submitted replay cannot
        disturb a job that is already flying again.
        """
        result = await self.connection.execute(
            """
            UPDATE stafett_jobs
            SET status = 'queued',
                attempt_offset = attempts,
                execute_after = $2
            WHERE id = $1 AND status = 'dead'
            """,
            job_id,
            execute_after,
        )
        return result == "UPDATE 1"

    async def cancel_if_queued(self, tenant_id: TenantId, job_id: JobId) -> bool:
        """Mark a queued job canceled. Returns whether a row was updated."""
        result = await self.connection.execute(
            """
            UPDATE stafett_jobs
            SET status = 'canceled'
            WHERE tenant_id = $1 AND id = $2 AND status = 'queued'
            """,
            str(tenant_id),
            job_id,
        )
        return result == "UPDATE 1"


def _job_from_record(row: asyncpg.Record) -> Job:
    # JSONB cells are decoded by the connection's orjson codec (ADR 0015).
    payload: object = row["payload"]
    headers_raw: object = row["headers"]
    if not isinstance(headers_raw, dict):
        raise TypeError("stafett_jobs.headers must be a JSON object")
    headers = {str(key): str(val) for key, val in headers_raw.items()}
    return Job(
        id=JobId(row["id"]),
        tenant_id=TenantId(row["tenant_id"]),
        url=row["url"],
        payload=payload,
        headers=headers,
        status=JobStatus(row["status"]),
        attempts=row["attempts"],
        created_at=row["created_at"],
        execute_after=row["execute_after"],
        attempt_offset=row["attempt_offset"],
        priority=row["priority"],
        dedupe_key=row["dedupe_key"],
        hop=row["hop"],
    )
