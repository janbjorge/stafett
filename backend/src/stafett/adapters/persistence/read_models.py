"""Aggregate read queries backing the control plane.

Query classes take a connection (ADR 0006); the ``Pg*`` wrapper owns the pool
and implements the domain's ``JobReadPort``. Nothing here selects ``payload`` or
``headers``: the dashboard must not be able to render them.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta
from typing import Protocol

import asyncpg

from stafett.domain.jobs.models import JobId, JobStatus, TenantId, utcnow
from stafett.domain.jobs.ports.output import JobReadPort
from stafett.domain.jobs.views import (
    DeadJob,
    DeadLetterPage,
    EndpointHealth,
    JobPage,
    JobSummary,
    QueueMetrics,
    StatusCounts,
    Throughput,
    ThroughputBucket,
)

# Window used by the "Delivered (24h)" metric and endpoint health.
ROLLING_WINDOW = timedelta(hours=24)

# Postgres has no portable URL parser, so the host is sliced out of the stored
# callback URL: everything between "//" and the next "/".
_HOST_EXPRESSION = "split_part(split_part(j.callback_url, '//', 2), '/', 1)"


class SupportsReadSql(Protocol):
    async def fetch(self, query: str, *args: object) -> list[asyncpg.Record]: ...

    async def fetchrow(self, query: str, *args: object) -> asyncpg.Record | None: ...

    async def fetchval(self, query: str, *args: object) -> object: ...


@dataclass(frozen=True, slots=True)
class JobReadQueries:
    connection: SupportsReadSql

    async def metrics(self, tenant_id: TenantId) -> QueueMetrics:
        row = await self.connection.fetchrow(
            """
            SELECT
                count(*) FILTER (WHERE status = 'queued') AS queued,
                count(*) FILTER (WHERE status = 'retrying') AS retrying,
                count(*) FILTER (WHERE status = 'dead') AS dead,
                count(*) FILTER (
                    WHERE status = 'delivered' AND updated_at >= $2
                ) AS delivered_recent
            FROM stafett_jobs
            WHERE tenant_id = $1
            """,
            str(tenant_id),
            utcnow() - ROLLING_WINDOW,
        )
        if row is None:
            return QueueMetrics()
        return QueueMetrics(
            queued=row["queued"],
            retrying=row["retrying"],
            dead=row["dead"],
            delivered_24h=row["delivered_recent"],
        )

    async def status_counts(self, tenant_id: TenantId) -> StatusCounts:
        rows = await self.connection.fetch(
            """
            SELECT status, count(*) AS total
            FROM stafett_jobs
            WHERE tenant_id = $1
            GROUP BY status
            """,
            str(tenant_id),
        )
        return StatusCounts(
            {JobStatus(row["status"]): row["total"] for row in rows}
        )

    async def page(
        self,
        tenant_id: TenantId,
        *,
        status: JobStatus | None = None,
        search: str | None = None,
        limit: int = 25,
        offset: int = 0,
    ) -> JobPage:
        status_filter = None if status is None else status.value
        term = _search_term(search)

        total = await self.connection.fetchval(
            f"""
            SELECT count(*)
            FROM stafett_jobs j
            WHERE {_LEDGER_PREDICATE}
            """,
            str(tenant_id),
            status_filter,
            term,
        )
        rows = await self.connection.fetch(
            f"""
            SELECT j.id, j.callback_url, j.status, j.attempts,
                   j.created_at, j.updated_at
            FROM stafett_jobs j
            WHERE {_LEDGER_PREDICATE}
            ORDER BY j.updated_at DESC, j.id
            LIMIT $4 OFFSET $5
            """,
            str(tenant_id),
            status_filter,
            term,
            limit,
            offset,
        )
        return JobPage(
            items=[_summary_from_record(row) for row in rows],
            total=int(total) if isinstance(total, int) else 0,
            limit=limit,
            offset=offset,
        )

    async def recent(
        self, tenant_id: TenantId, *, limit: int = 5
    ) -> Sequence[JobSummary]:
        rows = await self.connection.fetch(
            """
            SELECT id, callback_url, status, attempts, created_at, updated_at
            FROM stafett_jobs
            WHERE tenant_id = $1
            ORDER BY updated_at DESC, id
            LIMIT $2
            """,
            str(tenant_id),
            limit,
        )
        return [_summary_from_record(row) for row in rows]

    async def throughput(
        self, tenant_id: TenantId, *, minutes: int = 60, buckets: int = 20
    ) -> Throughput:
        """Delivery attempts per bucket across the trailing window.

        Bucket boundaries are computed here rather than in SQL: a plain
        integer-division GROUP BY stays on the ``created_at`` index, and filling
        the empty buckets is trivial in Python.
        """
        if buckets < 1 or minutes < 1:
            return Throughput()

        step = timedelta(minutes=minutes) / buckets
        end_at = utcnow()
        start_at = end_at - timedelta(minutes=minutes)

        rows = await self.connection.fetch(
            """
            SELECT
                floor(
                    extract(epoch FROM (a.created_at - $2::timestamptz))
                    / $3::float8
                )::int AS bucket,
                count(*) AS total
            FROM stafett_delivery_attempts a
            JOIN stafett_jobs j ON j.id = a.job_id AND j.tenant_id = $1
            WHERE a.created_at >= $2 AND a.created_at < $4
            GROUP BY 1
            """,
            str(tenant_id),
            start_at,
            step.total_seconds(),
            end_at,
        )
        counted = {int(row["bucket"]): int(row["total"]) for row in rows}
        return Throughput(
            buckets=tuple(
                ThroughputBucket(
                    start=start_at + step * index,
                    count=counted.get(index, 0),
                )
                for index in range(buckets)
            )
        )

    async def endpoint_health(
        self, tenant_id: TenantId, *, limit: int = 3
    ) -> Sequence[EndpointHealth]:
        rows = await self.connection.fetch(
            f"""
            SELECT
                {_HOST_EXPRESSION} AS host,
                count(*) FILTER (WHERE a.disposition = 'delivered') AS delivered,
                count(*) AS total,
                count(*) FILTER (WHERE a.disposition = 'dead') AS dead,
                percentile_disc(0.5) WITHIN GROUP (
                    ORDER BY a.latency_ms
                ) AS p50_latency_ms
            FROM stafett_delivery_attempts a
            JOIN stafett_jobs j ON j.id = a.job_id
            WHERE j.tenant_id = $1 AND a.created_at >= $2
            GROUP BY 1
            ORDER BY dead DESC, total DESC, host
            LIMIT $3
            """,
            str(tenant_id),
            utcnow() - ROLLING_WINDOW,
            limit,
        )
        return [
            EndpointHealth(
                host=row["host"],
                delivered=row["delivered"],
                total=row["total"],
                dead=row["dead"],
                p50_latency_ms=row["p50_latency_ms"],
            )
            for row in rows
        ]

    async def dead_letter(
        self, tenant_id: TenantId, *, limit: int = 25, offset: int = 0
    ) -> DeadLetterPage:
        total = await self.connection.fetchval(
            """
            SELECT count(*)
            FROM stafett_jobs
            WHERE tenant_id = $1 AND status = 'dead'
            """,
            str(tenant_id),
        )
        rows = await self.connection.fetch(
            """
            SELECT
                j.id,
                j.callback_url,
                j.attempts,
                j.updated_at AS died_at,
                last_attempt.error,
                last_attempt.status_code
            FROM stafett_jobs j
            LEFT JOIN LATERAL (
                SELECT a.error, a.status_code
                FROM stafett_delivery_attempts a
                WHERE a.job_id = j.id
                ORDER BY a.attempt DESC
                LIMIT 1
            ) AS last_attempt ON TRUE
            WHERE j.tenant_id = $1 AND j.status = 'dead'
            ORDER BY j.updated_at DESC, j.id
            LIMIT $2 OFFSET $3
            """,
            str(tenant_id),
            limit,
            offset,
        )
        return DeadLetterPage(
            items=[
                DeadJob(
                    id=JobId(row["id"]),
                    callback_url=row["callback_url"],
                    attempts=row["attempts"],
                    last_error=_last_error(row["error"], row["status_code"]),
                    died_at=row["died_at"],
                )
                for row in rows
            ],
            total=int(total) if isinstance(total, int) else 0,
        )


# Shared by the ledger's count and row queries so the two can never drift.
# $1 tenant, $2 optional status, $3 optional search term.
_LEDGER_PREDICATE = """
                j.tenant_id = $1
            AND ($2::text IS NULL OR j.status = $2::text)
            AND (
                $3::text IS NULL
                OR j.callback_url ILIKE '%' || $3::text || '%'
                OR replace(j.id::text, '-', '') LIKE $3::text || '%'
            )
"""


def _search_term(search: str | None) -> str | None:
    """Normalise a search box value, or ``None`` when it is not a filter.

    Job ids are displayed as ``jb_9f2a1c``, so that display prefix is stripped
    before matching against the stored UUID.
    """
    if search is None:
        return None
    term = search.strip()
    if not term:
        return None
    if term.startswith("jb_"):
        term = term[3:]
    return term


def _last_error(error: str | None, status_code: int | None) -> str | None:
    if error:
        return error
    return None if status_code is None else f"HTTP {status_code}"


def _summary_from_record(row: asyncpg.Record) -> JobSummary:
    return JobSummary(
        id=JobId(row["id"]),
        callback_url=row["callback_url"],
        status=JobStatus(row["status"]),
        attempts=row["attempts"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


class PgJobReadModel(JobReadPort):
    """Pool-backed ``JobReadPort`` for the control plane."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def metrics(self, tenant_id: TenantId) -> QueueMetrics:
        async with self._pool.acquire() as connection:
            return await JobReadQueries(connection).metrics(tenant_id)

    async def status_counts(self, tenant_id: TenantId) -> StatusCounts:
        async with self._pool.acquire() as connection:
            return await JobReadQueries(connection).status_counts(tenant_id)

    async def page(
        self,
        tenant_id: TenantId,
        *,
        status: JobStatus | None = None,
        search: str | None = None,
        limit: int = 25,
        offset: int = 0,
    ) -> JobPage:
        async with self._pool.acquire() as connection:
            return await JobReadQueries(connection).page(
                tenant_id,
                status=status,
                search=search,
                limit=limit,
                offset=offset,
            )

    async def recent(
        self, tenant_id: TenantId, *, limit: int = 5
    ) -> Sequence[JobSummary]:
        async with self._pool.acquire() as connection:
            return await JobReadQueries(connection).recent(tenant_id, limit=limit)

    async def throughput(
        self, tenant_id: TenantId, *, minutes: int = 60, buckets: int = 20
    ) -> Throughput:
        async with self._pool.acquire() as connection:
            return await JobReadQueries(connection).throughput(
                tenant_id, minutes=minutes, buckets=buckets
            )

    async def endpoint_health(
        self, tenant_id: TenantId, *, limit: int = 3
    ) -> Sequence[EndpointHealth]:
        async with self._pool.acquire() as connection:
            return await JobReadQueries(connection).endpoint_health(
                tenant_id, limit=limit
            )

    async def dead_letter(
        self, tenant_id: TenantId, *, limit: int = 25, offset: int = 0
    ) -> DeadLetterPage:
        async with self._pool.acquire() as connection:
            return await JobReadQueries(connection).dead_letter(
                tenant_id, limit=limit, offset=offset
            )
