"""The license key and usage tables hold the contract E5's endpoint relies on."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime

import asyncpg
import pytest
import pytest_asyncio

from stafett.adapters.persistence import open_connection

BUCKET = datetime(2026, 10, 24, 10, 5, tzinfo=UTC)

UPSERT = """
INSERT INTO stafett_usage_buckets (
    customer_id, license_id, bucket_start,
    attempts, delivered, retried, dead, delivered_bytes
)
VALUES ($1, $2, $3, $4, $4, 0, 0, $5)
ON CONFLICT (license_id, bucket_start) DO UPDATE SET
    attempts = GREATEST(stafett_usage_buckets.attempts, EXCLUDED.attempts),
    delivered = GREATEST(stafett_usage_buckets.delivered, EXCLUDED.delivered),
    delivered_bytes = GREATEST(
        stafett_usage_buckets.delivered_bytes, EXCLUDED.delivered_bytes
    )
"""


@pytest_asyncio.fixture
async def connection(dsn: str) -> AsyncIterator[asyncpg.Connection]:
    async with open_connection(dsn) as connection:
        yield connection


async def _issue_key(connection: asyncpg.Connection) -> uuid.UUID:
    key = uuid.uuid4()
    await connection.execute(
        """
        INSERT INTO stafett_license_keys (id, customer_id, name, issued_at, signing_kid)
        VALUES ($1, 'cus_000000000001', 'prod', now(), 'k1')
        """,
        key,
    )
    return key


async def test_a_resent_bucket_keeps_the_highest_totals(
    connection: asyncpg.Connection,
) -> None:
    key = await _issue_key(connection)
    await connection.execute(UPSERT, "cus_000000000001", key, BUCKET, 10, 1000)
    await connection.execute(UPSERT, "cus_000000000001", key, BUCKET, 7, 700)

    rows = await connection.fetch(
        """
        SELECT attempts, delivered_bytes FROM stafett_usage_buckets
        """
    )
    assert [tuple(row) for row in rows] == [(10, 1000)]


async def test_a_bucket_must_name_an_issued_key(
    connection: asyncpg.Connection,
) -> None:
    with pytest.raises(asyncpg.ForeignKeyViolationError):
        await connection.execute(UPSERT, "cus_000000000001", uuid.uuid4(), BUCKET, 1, 1)


async def test_counters_cannot_go_negative(connection: asyncpg.Connection) -> None:
    key = await _issue_key(connection)
    with pytest.raises(asyncpg.CheckViolationError):
        await connection.execute(UPSERT, "cus_000000000001", key, BUCKET, -1, 0)
