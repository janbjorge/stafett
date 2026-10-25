"""Data plane fixtures: an empty database per test, as on a customer's install.

These test pgqueuer's own ``pgq upgrade`` and operator tools against the
``stafett`` schema. ``stafett-worker setup`` runs the same upgrade first.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager

import asyncpg
import pytest
import pytest_asyncio
from pgqueuer.domain.settings import DBSettings, db_settings

from tests.conftest import dsn_for, pgq

SCHEMA = "stafett"
CHANNEL = "stafett_ch_pgqueuer"

__all__ = ["CHANNEL", "SCHEMA", "pgq", "pgqueuer_connection"]


@asynccontextmanager
async def pgqueuer_connection(dsn: str) -> AsyncIterator[asyncpg.Connection]:
    """A plain connection, never one with a JSON codec.

    pgqueuer hands asyncpg JSON already encoded as text; a jsonb codec would
    encode it again and store headers as a JSON string, which ``pgq failed``
    then cannot read.
    """
    connection = await asyncpg.connect(dsn)
    try:
        yield connection
    finally:
        await connection.close()


@pytest_asyncio.fixture
async def empty_db(postgres_container: str) -> AsyncIterator[str]:
    name = f"dataplane_{uuid.uuid4().hex}"
    admin_dsn = dsn_for(postgres_container, "postgres")
    async with asyncpg.create_pool(dsn=admin_dsn) as pool:
        await pool.execute(f"CREATE DATABASE {name}")
        try:
            yield dsn_for(postgres_container, name)
        finally:
            await pool.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@pytest_asyncio.fixture
async def stafett_db(empty_db: str) -> str:
    code, output = await pgq(empty_db, "upgrade")
    assert code == 0, output
    return empty_db


@pytest.fixture
def stafett_settings(monkeypatch: pytest.MonkeyPatch) -> Iterator[DBSettings]:
    """Point pgqueuer's process-wide settings at schema ``stafett``.

    pgqueuer caches ``db_settings()``; clearing it on the way out lets the
    next test read the restored environment.
    """
    monkeypatch.setenv("PGQUEUER_SCHEMA", SCHEMA)
    monkeypatch.setenv("PGQUEUER_CHANNEL", CHANNEL)
    db_settings.cache_clear()
    yield db_settings()
    db_settings.cache_clear()
