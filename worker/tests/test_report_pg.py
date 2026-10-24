"""The usage report: changed buckets out, ``reported_at`` back (ADR 0002)."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta

import asyncpg
import httpx2
import orjson
import pytest
import pytest_asyncio
from pydantic import SecretStr

from stafett_worker import __version__
from stafett_worker.report import MAX_BUCKETS, REPORT_LOCK, Reporter
from stafett_worker.settings import Role
from stafett_worker.usage import Heartbeat

KEY = "stk_test-key"
URL = "https://portal.test/v1/usage"
START = datetime(2026, 10, 24, 10, 0, tzinfo=UTC)

Respond = Callable[[httpx2.Request], Awaitable[httpx2.Response]]


class Portal:
    """A fake stafett.dev: records each report, answers the next status."""

    def __init__(self) -> None:
        self.statuses: list[int] = []
        self.reports: list[dict[str, object]] = []
        self.requests: list[httpx2.Request] = []
        self.on_request: Callable[[], Awaitable[None]] | None = None

    async def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        self.reports.append(orjson.loads(request.content))
        if self.on_request is not None:
            await self.on_request()
        return httpx2.Response(self.statuses.pop(0) if self.statuses else 202)

    def starts(self, report: int = -1) -> list[str]:
        buckets = self.reports[report]["buckets"]
        assert isinstance(buckets, list)
        return [bucket["start"] for bucket in buckets]


@pytest_asyncio.fixture
async def portal() -> Portal:
    return Portal()


@pytest_asyncio.fixture
async def reporter(pool: asyncpg.Pool, portal: Portal) -> AsyncIterator[Reporter]:
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(portal)) as client:
        yield Reporter(pool, client, url=URL, license_key=SecretStr(KEY))


def at(minutes: int) -> datetime:
    return START + timedelta(minutes=minutes)


def wire(start: datetime) -> str:
    return start.strftime("%Y-%m-%dT%H:%M:%SZ")


async def seed(
    pool: asyncpg.Pool, start: datetime, *, attempts: int = 1, reported: bool = False
) -> None:
    await pool.execute(
        """
        INSERT INTO stafett.usage
            (bucket_start, attempts, delivered, delivered_bytes, reported_at)
        VALUES (
            $1, $2::BIGINT, $2::BIGINT, 10 * $2::BIGINT,
            CASE WHEN $3 THEN now() END
        )
        """,
        start,
        attempts,
        reported,
    )


async def changed(pool: asyncpg.Pool) -> list[datetime]:
    rows = await pool.fetch(
        """
        SELECT bucket_start FROM stafett.usage
        WHERE reported_at IS NULL OR updated_at > reported_at
        ORDER BY bucket_start
        """
    )
    return [row["bucket_start"] for row in rows]


async def test_a_report_carries_counts_and_versions_only(
    reporter: Reporter, portal: Portal, pool: asyncpg.Pool
) -> None:
    await seed(pool, at(0), attempts=4)
    await Heartbeat(Role.worker).beat(pool)
    await Heartbeat(Role.worker).beat(pool)
    await Heartbeat(Role.api).beat(pool)

    await reporter.report_once()

    [request] = portal.requests
    assert request.headers["authorization"] == f"Bearer {KEY}"
    [report] = portal.reports
    postgres_version = report.pop("postgres_version")
    assert isinstance(postgres_version, str) and postgres_version.startswith("17.")
    assert report == {
        "worker_version": __version__,
        "replicas": {"api": 1, "worker": 2},
        "buckets": [
            {
                "start": wire(at(0)),
                "attempts": 4,
                "delivered": 4,
                "retried": 0,
                "dead": 0,
                "delivered_bytes": 40,
            }
        ],
    }
    assert await changed(pool) == []


async def test_only_changed_buckets_are_sent(
    reporter: Reporter, portal: Portal, pool: asyncpg.Pool
) -> None:
    await seed(pool, at(0), reported=True)
    await seed(pool, at(5))
    await seed(pool, at(10), reported=True)
    # A later flush into an already reported bucket makes it changed again.
    await pool.execute(
        """
        UPDATE stafett.usage SET attempts = attempts + 1, updated_at = now()
        WHERE bucket_start = $1
        """,
        at(10),
    )

    await reporter.report_once()

    assert portal.starts() == [wire(at(5)), wire(at(10))]


async def test_a_failed_report_loses_nothing(
    reporter: Reporter, portal: Portal, pool: asyncpg.Pool
) -> None:
    await seed(pool, at(0))
    portal.statuses = [500]

    await reporter.report_once()
    assert await changed(pool) == [at(0)]

    await reporter.report_once()
    assert portal.starts(0) == portal.starts(1) == [wire(at(0))]
    assert await changed(pool) == []

    await reporter.report_once()
    assert portal.starts() == []


async def test_a_rejected_key_logs_an_error_and_returns(
    reporter: Reporter,
    portal: Portal,
    pool: asyncpg.Pool,
    caplog: pytest.LogCaptureFixture,
) -> None:
    await seed(pool, at(0))
    portal.statuses = [401]

    await reporter.report_once()

    assert await changed(pool) == [at(0)]
    assert any(
        r.levelname == "ERROR" and "rejected the license key" in r.message
        for r in caplog.records
    )
    assert all(KEY not in str(r.__dict__) for r in caplog.records)


async def test_a_day_of_backlog_drains_over_cycles(
    reporter: Reporter, portal: Portal, pool: asyncpg.Pool
) -> None:
    await pool.execute(
        """
        INSERT INTO stafett.usage (bucket_start, attempts)
        SELECT $1::TIMESTAMPTZ + n * INTERVAL '5 minutes', 1
        FROM generate_series(0, $2 - 1) AS n
        """,
        START,
        MAX_BUCKETS + 12,
    )

    await reporter.report_once()
    await reporter.report_once()
    await reporter.report_once()

    first, second, third = (portal.starts(n) for n in range(3))
    assert (len(first), len(second), len(third)) == (MAX_BUCKETS, 12, 0)
    # Oldest first, so the backlog drains in order.
    assert first[0] == wire(at(0))
    assert second[0] == wire(at(5 * MAX_BUCKETS))


async def test_a_flush_during_the_report_is_sent_next_cycle(
    reporter: Reporter, portal: Portal, pool: asyncpg.Pool
) -> None:
    await seed(pool, at(0))

    async def another_replica_flushes() -> None:
        await pool.execute(
            """
            UPDATE stafett.usage SET attempts = attempts + 1, updated_at = now()
            """
        )

    portal.on_request = another_replica_flushes
    await reporter.report_once()
    portal.on_request = None

    assert await changed(pool) == [at(0)]
    await reporter.report_once()
    buckets = portal.reports[-1]["buckets"]
    assert isinstance(buckets, list)
    assert buckets[0]["attempts"] == 2


async def test_only_one_replica_reports_per_cycle(
    reporter: Reporter, portal: Portal, pool: asyncpg.Pool, dsn: str
) -> None:
    await seed(pool, at(0))
    other = await asyncpg.connect(dsn)
    try:
        assert await other.fetchval(
            """
            SELECT pg_try_advisory_lock($1)
            """,
            REPORT_LOCK,
        )
        await reporter.report_once()
    finally:
        await other.close()

    assert portal.requests == []
    await reporter.report_once()
    assert len(portal.requests) == 1


async def test_retention_prunes_only_what_is_safe(
    reporter: Reporter, pool: asyncpg.Pool
) -> None:
    old = datetime.now(UTC) - timedelta(days=8)
    await seed(pool, old, reported=True)
    await seed(pool, old + timedelta(minutes=5))
    await pool.execute(
        """
        INSERT INTO stafett.workers (id, role, version, seen_at)
        VALUES ('gone', 'worker', '0', now() - INTERVAL '2 hours')
        """
    )

    await reporter.report_once()

    rows = await pool.fetch(
        """
        SELECT bucket_start FROM stafett.usage
        """
    )
    # The unreported bucket stays, so an outage can still be backfilled.
    assert [row["bucket_start"] for row in rows] == [old + timedelta(minutes=5)]
    assert (
        await pool.fetchval(
            """
            SELECT count(*) FROM stafett.workers
            """
        )
        == 0
    )
