"""Postgres adapter for Stafett delivery-attempt history."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import asyncpg

from stafett.domain.jobs.delivery import DeliveryAttempt
from stafett.domain.jobs.ports.output import DeliveryAttemptLogPort


class SupportsDeliveryLogSql(Protocol):
    async def execute(self, query: str, *args: object) -> object: ...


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


class PgDeliveryAttemptLog(DeliveryAttemptLogPort):
    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def record(self, attempt: DeliveryAttempt) -> None:
        async with self._pool.acquire() as connection:
            await DeliveryAttemptLogQueries(connection).record(attempt)
