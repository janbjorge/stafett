"""Postgres adapter for Stafett delivery-attempt history."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

import asyncpg

from stafett.domain.jobs.delivery import DeliveryAttempt, DeliveryDisposition
from stafett.domain.jobs.models import JobId
from stafett.domain.jobs.ports.output import DeliveryAttemptLogPort


class SupportsDeliveryLogSql(Protocol):
    async def execute(self, query: str, *args: object) -> object: ...

    async def fetch(self, query: str, *args: object) -> list[asyncpg.Record]: ...


@dataclass(frozen=True, slots=True)
class DeliveryAttemptLogQueries:
    connection: SupportsDeliveryLogSql

    async def record(self, attempt: DeliveryAttempt) -> None:
        await self.connection.execute(
            """
            INSERT INTO stafett_delivery_attempts (
                job_id, attempt, disposition, status_code, error,
                latency_ms, response_snippet, created_at
            )
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
            ON CONFLICT (job_id, attempt) DO UPDATE SET
                disposition = EXCLUDED.disposition,
                status_code = EXCLUDED.status_code,
                error = EXCLUDED.error,
                latency_ms = EXCLUDED.latency_ms,
                response_snippet = EXCLUDED.response_snippet,
                created_at = EXCLUDED.created_at
            """,
            attempt.job_id,
            attempt.attempt,
            attempt.disposition.value,
            attempt.status_code,
            attempt.error,
            attempt.latency_ms,
            attempt.response_snippet,
            attempt.created_at,
        )

    async def list_for_job(self, job_id: JobId) -> Sequence[DeliveryAttempt]:
        """Attempt history for one job, oldest first, as the detail page shows."""
        rows = await self.connection.fetch(
            """
            SELECT job_id, attempt, disposition, status_code, error,
                   latency_ms, response_snippet, created_at
            FROM stafett_delivery_attempts
            WHERE job_id = $1
            ORDER BY attempt
            """,
            job_id,
        )
        return [_attempt_from_record(row) for row in rows]


def _attempt_from_record(row: asyncpg.Record) -> DeliveryAttempt:
    return DeliveryAttempt(
        job_id=JobId(row["job_id"]),
        attempt=row["attempt"],
        disposition=DeliveryDisposition(row["disposition"]),
        status_code=row["status_code"],
        error=row["error"],
        latency_ms=row["latency_ms"],
        response_snippet=row["response_snippet"],
        created_at=row["created_at"],
    )


class PgDeliveryAttemptLog(DeliveryAttemptLogPort):
    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def record(self, attempt: DeliveryAttempt) -> None:
        async with self._pool.acquire() as connection:
            await DeliveryAttemptLogQueries(connection).record(attempt)

    async def list_for_job(self, job_id: JobId) -> Sequence[DeliveryAttempt]:
        async with self._pool.acquire() as connection:
            return await DeliveryAttemptLogQueries(connection).list_for_job(job_id)
