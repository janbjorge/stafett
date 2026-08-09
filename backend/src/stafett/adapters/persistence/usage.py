"""Postgres counters for enqueue admission control (ADR 0030)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

import asyncpg

from stafett.domain.jobs.models import RecentEnqueues, TenantId

# Statuses that still owe a delivery. Terminal rows never count against the
# backlog cap, so a tenant's history stays free.
ACTIVE_STATUSES = ("queued", "delivering", "retrying")


@dataclass(frozen=True, slots=True)
class PgTenantUsage:
    pool: asyncpg.Pool

    async def recent_enqueues(
        self, tenant_id: TenantId, *, since: datetime
    ) -> RecentEnqueues:
        # Bounded by stafett_jobs_tenant_created_idx: only rows inside the
        # window are visited, however large the tenant's history grows.
        row = await self.pool.fetchrow(
            """
            SELECT count(*) AS count, min(created_at) AS oldest_at
            FROM stafett_jobs
            WHERE tenant_id = $1 AND created_at > $2
            """,
            str(tenant_id),
            since,
        )
        if row is None:  # pragma: no cover - an aggregate always returns a row
            return RecentEnqueues(count=0, oldest_at=None)
        return RecentEnqueues(count=row["count"], oldest_at=row["oldest_at"])

    async def active_count(self, tenant_id: TenantId) -> int:
        count: int = await self.pool.fetchval(
            """
            SELECT count(*)
            FROM stafett_job_state
            WHERE tenant_id = $1 AND status = ANY($2::text[])
            """,
            str(tenant_id),
            list(ACTIVE_STATUSES),
        )
        return count
