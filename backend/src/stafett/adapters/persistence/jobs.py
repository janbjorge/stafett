"""Postgres queries for Stafett-owned job state."""

from __future__ import annotations

import json
from dataclasses import dataclass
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
                id, tenant_id, callback_url, payload, headers, status,
                attempts, created_at, execute_after
            )
            VALUES ($1, $2, $3, $4::jsonb, $5::jsonb, $6, $7, $8, $9)
            """,
            job.id,
            str(job.tenant_id),
            job.callback_url,
            json.dumps(job.payload),
            json.dumps(dict(job.headers)),
            job.status.value,
            job.attempts,
            job.created_at,
            job.execute_after,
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


def _job_from_record(row: asyncpg.Record) -> Job:
    payload: object = (
        json.loads(row["payload"]) if row["payload"] is not None else None
    )
    headers: dict[str, str] = json.loads(row["headers"])
    return Job(
        id=JobId(row["id"]),
        tenant_id=TenantId(row["tenant_id"]),
        callback_url=row["callback_url"],
        payload=payload,
        headers=headers,
        status=JobStatus(row["status"]),
        attempts=row["attempts"],
        created_at=row["created_at"],
        execute_after=row["execute_after"],
    )
