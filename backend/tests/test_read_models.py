"""Control-plane read queries and the database-side change feed."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import TYPE_CHECKING

import asyncpg
import pytest
from asyncpg.pool import PoolConnectionProxy

from stafett.adapters.events import open_broker
from stafett.adapters.persistence import JobQueries, JobReadQueries, open_pool
from stafett.domain.jobs.models import Job, JobId, JobStatus, TenantId, utcnow
from stafett.domain.jobs.views import Health
from tests.engine_state import log_attempt, seed_job

# A pool hands out a proxy rather than a bare Connection; the query classes
# accept either because they are typed against a structural protocol. Only the
# stubs are generic, so the parameterised form stays behind TYPE_CHECKING.
if TYPE_CHECKING:
    DbConnection = PoolConnectionProxy[asyncpg.Record]
else:
    DbConnection = PoolConnectionProxy

TENANT = TenantId("integration")
OTHER_TENANT = TenantId("someone-else")


def _job(
    url: str = "https://api.acme.dev/webhooks/ship",
    *,
    status: JobStatus = JobStatus.queued,
    attempts: int = 0,
    tenant: TenantId = TENANT,
) -> Job:
    return Job(tenant_id=tenant, url=url, status=status, attempts=attempts)


async def _seed(connection: DbConnection, *jobs: Job) -> dict[JobId, int]:
    """Insert each job plus the engine state that puts it in its status.

    Status and attempts are derived from pgqueuer's tables now, so seeding is
    writing what the engine would have written. Returns the engine job ids, for
    tests that go on to add attempts.
    """
    return {
        job.id: await seed_job(
            connection, job, status=job.status, attempts=job.attempts
        )
        for job in jobs
    }


@pytest.fixture
async def connection(dsn: str) -> AsyncIterator[DbConnection]:
    """A pooled connection against a fresh per-test database."""
    async with open_pool(dsn, max_size=4) as pool:
        async with pool.acquire() as conn:
            yield conn


# ------------------------------------------------------------------ metrics


async def test_metrics_count_by_status_and_are_tenant_scoped(
    connection: DbConnection,
) -> None:
    await _seed(
        connection,
        _job(status=JobStatus.queued),
        _job(status=JobStatus.queued),
        _job(status=JobStatus.retrying),
        _job(status=JobStatus.dead),
        _job(status=JobStatus.delivered),
        _job(status=JobStatus.dead, tenant=OTHER_TENANT),
    )

    metrics = await JobReadQueries(connection).metrics(TENANT)

    assert (metrics.queued, metrics.retrying, metrics.dead) == (2, 1, 1)
    assert metrics.delivered_24h == 1


async def test_delivered_metric_ignores_jobs_older_than_the_window(
    connection: DbConnection,
) -> None:
    job = _job(status=JobStatus.delivered)
    await _seed(connection, job)

    # updated_at is trigger-maintained, so it has to be suspended to backdate.
    await connection.execute(
        "ALTER TABLE stafett_jobs DISABLE TRIGGER stafett_jobs_touch_updated_at"
    )
    await connection.execute(
        "UPDATE stafett_jobs SET updated_at = $2 WHERE id = $1",
        job.id,
        utcnow() - timedelta(days=2),
    )
    await connection.execute(
        "ALTER TABLE stafett_jobs ENABLE TRIGGER stafett_jobs_touch_updated_at"
    )

    metrics = await JobReadQueries(connection).metrics(TENANT)
    assert metrics.delivered_24h == 0


async def test_status_counts_back_the_filter_chips(
    connection: DbConnection,
) -> None:
    await _seed(
        connection,
        _job(status=JobStatus.queued),
        _job(status=JobStatus.dead),
        _job(status=JobStatus.dead),
    )

    counts = await JobReadQueries(connection).status_counts(TENANT)

    assert counts.total == 3
    assert counts.of(JobStatus.dead) == 2
    assert counts.of(JobStatus.delivered) == 0


# ------------------------------------------------------------------- ledger


async def test_ledger_pages_and_reports_the_unpaged_total(
    connection: DbConnection,
) -> None:
    await _seed(connection, *[_job() for _ in range(5)])
    reads = JobReadQueries(connection)

    first = await reads.page(TENANT, limit=2, offset=0)
    second = await reads.page(TENANT, limit=2, offset=2)

    assert first.total == 5
    assert len(first.items) == 2
    assert first.has_next is True
    # Pages must not overlap.
    assert {job.id for job in first.items}.isdisjoint({job.id for job in second.items})


async def test_ledger_filters_by_status(connection: DbConnection) -> None:
    dead = _job(status=JobStatus.dead)
    await _seed(connection, dead, _job(status=JobStatus.queued))

    page = await JobReadQueries(connection).page(TENANT, status=JobStatus.dead)

    assert [job.id for job in page.items] == [dead.id]
    assert page.total == 1


async def test_ledger_search_matches_endpoint_substring(
    connection: DbConnection,
) -> None:
    acme = _job("https://api.acme.dev/webhooks/ship")
    await _seed(connection, acme, _job("https://hooks.lumio.io/orders"))

    page = await JobReadQueries(connection).page(TENANT, search="acme")

    assert [job.id for job in page.items] == [acme.id]


async def test_ledger_search_matches_the_displayed_job_id_prefix(
    connection: DbConnection,
) -> None:
    """The UI shows jb_9f2a1c, so pasting that back must find the job."""
    job = _job()
    await _seed(connection, job, _job())
    displayed = f"jb_{str(job.id).replace('-', '')[:6]}"

    page = await JobReadQueries(connection).page(TENANT, search=displayed)

    assert [item.id for item in page.items] == [job.id]


async def test_blank_search_is_not_a_filter(
    connection: DbConnection,
) -> None:
    await _seed(connection, _job(), _job())

    page = await JobReadQueries(connection).page(TENANT, search="   ")
    assert page.total == 2


async def test_recent_is_tenant_scoped_and_limited(
    connection: DbConnection,
) -> None:
    mine = _job()
    await _seed(connection, mine, _job(tenant=OTHER_TENANT))

    recent = await JobReadQueries(connection).recent(TENANT, limit=5)

    assert [job.id for job in recent] == [mine.id]


async def test_recent_respects_its_limit(
    connection: DbConnection,
) -> None:
    await _seed(connection, *[_job() for _ in range(4)])

    assert len(await JobReadQueries(connection).recent(TENANT, limit=2)) == 2


# -------------------------------------------------------------- aggregates


async def test_throughput_fills_empty_buckets_and_counts_attempts(
    connection: DbConnection,
) -> None:
    job = _job()
    engine_ids = await _seed(connection, job)
    for _ in range(2):
        await log_attempt(connection, engine_ids[job.id])

    throughput = await JobReadQueries(connection).throughput(
        TENANT, minutes=60, buckets=20
    )

    # Every bucket is present even though only the most recent has traffic.
    assert len(throughput.buckets) == 20
    assert sum(bucket.count for bucket in throughput.buckets) == 2
    assert throughput.peak == 2


async def test_endpoint_health_groups_by_host_and_bands_the_result(
    connection: DbConnection,
) -> None:
    healthy = _job("https://api.acme.dev/webhooks/ship", status=JobStatus.delivered)
    failing = _job("https://cb.northwind.app/sync", status=JobStatus.dead)
    await seed_job(
        connection,
        healthy,
        status=JobStatus.delivered,
        attempts=1,
        last_status_code=200,
        last_latency_ms=210,
    )
    await seed_job(
        connection,
        failing,
        status=JobStatus.dead,
        attempts=1,
        last_latency_ms=5000,
    )

    health = await JobReadQueries(connection).endpoint_health(TENANT, limit=3)
    by_host = {item.host: item for item in health}

    assert by_host["api.acme.dev"].health is Health.green
    assert by_host["api.acme.dev"].p50_latency_ms == 210
    # A dead delivery is surfaced first and always reads red.
    assert health[0].host == "cb.northwind.app"
    assert by_host["cb.northwind.app"].health is Health.red


# ------------------------------------------------------------------ the DLQ


async def test_dead_letter_lists_only_dead_jobs_with_their_last_error(
    connection: DbConnection,
) -> None:
    dead = _job("https://cb.northwind.app/sync", status=JobStatus.dead)
    engine_id = await seed_job(connection, dead, status=JobStatus.dead, attempts=1)
    await _seed(connection, _job(status=JobStatus.queued))
    await log_attempt(connection, engine_id, status="failed", error="connect timeout")

    page = await JobReadQueries(connection).dead_letter(TENANT)

    assert page.total == 1
    assert page.items[0].id == dead.id
    # The most recent attempt is the one that killed it.
    assert page.items[0].last_error == "connect timeout"


async def test_dead_letter_falls_back_to_the_status_code_when_there_is_no_error(
    connection: DbConnection,
) -> None:
    dead = _job(status=JobStatus.dead)
    engine_id = await seed_job(
        connection, dead, status=JobStatus.dead, last_status_code=422
    )
    # A held job whose log row carries no message: the DLQ falls back to the
    # status code the ledger kept from the final attempt.
    await connection.execute(
        "UPDATE pgqueuer_log SET traceback = NULL WHERE job_id = $1", engine_id
    )

    page = await JobReadQueries(connection).dead_letter(TENANT)
    assert page.items[0].last_error == "HTTP 422"


async def test_dead_job_without_any_failure_message_still_lists(
    connection: DbConnection,
) -> None:
    """The LATERAL join must be an outer join, not an inner one."""
    dead = _job(status=JobStatus.dead)
    engine_id = await seed_job(connection, dead, status=JobStatus.dead)
    # Held with nothing quotable: no traceback anywhere, and no final status
    # code on the ledger either.
    await connection.execute(
        "UPDATE pgqueuer_log SET traceback = NULL WHERE job_id = $1", engine_id
    )

    page = await JobReadQueries(connection).dead_letter(TENANT)

    assert page.total == 1
    assert page.items[0].last_error is None


# ------------------------------------------------------------- change feed


async def test_updated_at_is_maintained_by_the_trigger(
    connection: DbConnection,
) -> None:
    job = _job()
    await _seed(connection, job)
    before = await connection.fetchval(
        "SELECT updated_at FROM stafett_jobs WHERE id = $1", job.id
    )

    await JobQueries(connection).touch(job.id)

    after = await connection.fetchval(
        "SELECT updated_at FROM stafett_jobs WHERE id = $1", job.id
    )
    assert after > before


async def test_job_status_change_notifies_listeners(dsn: str) -> None:
    """The trigger is the only thing both the API and the worker share."""
    async with open_pool(dsn, max_size=4) as pool, open_broker(dsn) as broker:
        async with broker.subscribe() as queue:
            job = _job()
            async with pool.acquire() as conn:
                await seed_job(conn, job)

            inserted = await asyncio.wait_for(queue.get(), timeout=5)
            assert inserted.tenant_id == TENANT
            # Carried so a per-job API stream can filter the shared feed.
            assert inserted.job_id == job.id

            # A transition the engine owns still has to reach the feed, which is
            # why the writes that cause one touch the ledger.
            async with pool.acquire() as conn:
                await JobQueries(conn).touch(job.id)

            moved = await asyncio.wait_for(queue.get(), timeout=5)
            assert moved.job_id == job.id
