"""``stafett-worker setup``, the usage meter, and the heartbeat (ADR 0002)."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime

import asyncpg
import pytest
import pytest_asyncio

from stafett_worker.delivery import Disposition, Failure, Outcome
from stafett_worker.schema import SetupRequiredError, require_setup, setup
from stafett_worker.settings import Role
from stafett_worker.usage import Heartbeat, UsageMeter, bucket_start
from tests.conftest import dsn_for, pgq

DELIVERED = Outcome(Disposition.delivered, status_code=204, sent_bytes=100)
RETRIED = Outcome(Disposition.retry, status_code=503, sent_bytes=100)
DEAD = Outcome(Disposition.dead, failure=Failure.connect_error)


@pytest_asyncio.fixture
async def empty_dsn(postgres_container: str) -> AsyncIterator[str]:
    name = f"empty_{uuid.uuid4().hex}"
    admin = await asyncpg.connect(dsn_for(postgres_container, "postgres"))
    try:
        await admin.execute(f"CREATE DATABASE {name}")
        yield dsn_for(postgres_container, name)
    finally:
        await admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        await admin.close()


async def usage_rows(pool: asyncpg.Pool) -> list[asyncpg.Record]:
    return await pool.fetch(
        """
        SELECT bucket_start, attempts, delivered, retried, dead, delivered_bytes
        FROM stafett.usage ORDER BY bucket_start
        """
    )


class Clock:
    def __init__(self, at: datetime) -> None:
        self.at = at

    def __call__(self) -> datetime:
        return self.at


async def test_setup_installs_what_pgq_upgrade_would_and_reruns(
    empty_dsn: str,
) -> None:
    connection = await asyncpg.connect(empty_dsn)
    try:
        with pytest.raises(SetupRequiredError) as missing:
            await require_setup(connection)
        assert "stafett.usage" in missing.value.missing

        await setup(empty_dsn)
        await setup(empty_dsn)

        await require_setup(connection)
    finally:
        await connection.close()
    # pgqueuer's own planner sees nothing left to do.
    code, output = await pgq(empty_dsn, "upgrade", "--plan")
    assert code == 0, output
    assert "already up to date" in output


def test_buckets_are_five_minutes_from_the_origin() -> None:
    at = datetime(2026, 10, 24, 10, 9, 59, 999999, tzinfo=UTC)

    assert bucket_start(at) == datetime(2026, 10, 24, 10, 5, tzinfo=UTC)
    assert bucket_start(datetime(2026, 10, 24, 10, 10, tzinfo=UTC)) == datetime(
        2026, 10, 24, 10, 10, tzinfo=UTC
    )


async def test_attempts_land_in_their_bucket_across_a_boundary(
    pool: asyncpg.Pool,
) -> None:
    clock = Clock(datetime(2026, 10, 24, 10, 9, 59, tzinfo=UTC))
    meter = UsageMeter(now=clock)
    meter.record(DELIVERED)
    meter.record(RETRIED)
    clock.at = datetime(2026, 10, 24, 10, 10, 0, tzinfo=UTC)
    meter.record(DEAD)

    await meter.flush(pool)

    first, second = await usage_rows(pool)
    assert first["bucket_start"] == datetime(2026, 10, 24, 10, 5, tzinfo=UTC)
    assert (first["attempts"], first["delivered"], first["retried"]) == (2, 1, 1)
    assert first["delivered_bytes"] == 200
    assert second["bucket_start"] == datetime(2026, 10, 24, 10, 10, tzinfo=UTC)
    assert (second["attempts"], second["dead"], second["delivered_bytes"]) == (
        1,
        1,
        0,
    )


async def test_two_workers_add_to_the_same_bucket(pool: asyncpg.Pool) -> None:
    clock = Clock(datetime(2026, 10, 24, 10, 6, tzinfo=UTC))
    one, two = UsageMeter(now=clock), UsageMeter(now=clock)
    one.record(DELIVERED)
    two.record(DELIVERED)
    two.record(DEAD)

    await one.flush(pool)
    await two.flush(pool)
    await one.flush(pool)  # nothing new: adds nothing

    [row] = await usage_rows(pool)
    assert (row["attempts"], row["delivered"], row["dead"]) == (3, 2, 1)
    assert row["delivered_bytes"] == 200


async def test_a_failed_flush_keeps_its_counts(pool: asyncpg.Pool, dsn: str) -> None:
    meter = UsageMeter()
    meter.record(DELIVERED)
    closed = await asyncpg.create_pool(dsn, min_size=0)
    await closed.close()

    with pytest.raises(asyncpg.InterfaceError):
        await meter.flush(closed)
    meter.record(DELIVERED)
    await meter.flush(pool)

    [row] = await usage_rows(pool)
    assert row["attempts"] == 2


async def test_a_heartbeat_is_one_row_until_it_leaves(pool: asyncpg.Pool) -> None:
    heartbeat = Heartbeat(Role.worker)

    await heartbeat.beat(pool)
    await heartbeat.beat(pool)
    rows = await pool.fetch(
        """
        SELECT id, role FROM stafett.workers
        """
    )
    assert [(r["id"], r["role"]) for r in rows] == [(heartbeat.id, "worker")]

    await heartbeat.leave(pool)
    assert (
        await pool.fetchval(
            """
            SELECT count(*) FROM stafett.workers
            """
        )
        == 0
    )
