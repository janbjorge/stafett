"""PgTenantUsage counters against real Postgres (ADR 0004)."""

from __future__ import annotations

from datetime import timedelta

from stafett.adapters.persistence import PgTenantUsage, open_pool
from stafett.adapters.queue.pgqueuer_backend import PgQueuerBackend
from stafett.domain.jobs import Job, TenantId
from stafett.domain.jobs.models import utcnow


async def test_counters_scope_to_tenant_window_and_active_statuses(dsn: str) -> None:
    tenant = TenantId("usage")
    other = TenantId("other")

    async with open_pool(dsn, max_size=4) as pool:
        backend = PgQueuerBackend(pool)
        usage = PgTenantUsage(pool)

        first = Job(tenant_id=tenant, url="https://customer.example/a")
        second = Job(tenant_id=tenant, url="https://customer.example/b")
        foreign = Job(tenant_id=other, url="https://customer.example/c")
        for job in (first, second, foreign):
            await backend.enqueue(job)

        recent = await usage.recent_enqueues(
            tenant, since=utcnow() - timedelta(minutes=1)
        )
        assert recent.count == 2
        assert recent.oldest_at == first.created_at

        assert await usage.active_count(tenant) == 2
        assert await usage.active_count(other) == 1

        # Terminal rows drop out of the backlog immediately. Delivery is the
        # engine's to record, so this is what it does on success: the queue row
        # goes, and the log says why.
        async with pool.acquire() as connection:
            await connection.execute(
                """
                WITH gone AS (
                    DELETE FROM pgqueuer q
                    USING stafett_jobs j
                    WHERE j.engine_job_id = q.id AND j.id = $1
                    RETURNING q.id, q.entrypoint, q.priority
                )
                INSERT INTO pgqueuer_log (job_id, status, entrypoint, priority)
                SELECT id, 'successful', entrypoint, priority FROM gone
                """,
                first.id,
            )
        assert await usage.active_count(tenant) == 1

        # Nothing counts outside the window.
        empty = await usage.recent_enqueues(
            tenant, since=utcnow() + timedelta(minutes=1)
        )
        assert empty.count == 0
        assert empty.oldest_at is None
