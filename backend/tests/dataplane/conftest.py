"""Data plane fixtures: an empty database per test, as on a customer's install.

pgqueuer's own ``pgq upgrade`` creates and upgrades the ``stafett`` schema;
Stafett ships no SQL for it. The Helm chart runs the same command.
"""

from __future__ import annotations

import asyncio
import os
import sys
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from pathlib import Path

import asyncpg
import pytest
import pytest_asyncio
from pgqueuer.domain.settings import DBSettings, db_settings

from tests.conftest import build_dsn_for

SCHEMA = "stafett"
CHANNEL = "stafett_ch_pgqueuer"
PGQ = Path(sys.executable).parent / "pgq"


async def pgq(dsn: str, *args: str) -> tuple[int, str]:
    env = {
        **os.environ,
        "PGDSN": dsn,
        "PGQUEUER_SCHEMA": SCHEMA,
        "PGQUEUER_CHANNEL": CHANNEL,
    }
    process = await asyncio.create_subprocess_exec(
        PGQ,
        *args,
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    stdout, _ = await process.communicate()
    assert process.returncode is not None
    return process.returncode, stdout.decode()


@asynccontextmanager
async def pgqueuer_connection(dsn: str) -> AsyncIterator[asyncpg.Connection]:
    """A plain connection, never one with a JSON codec.

    pgqueuer hands asyncpg JSON already encoded as text; a jsonb codec would
    encode it again and store headers as a JSON string, which ``pgq failed``
    then cannot read. Kept apart from the portal's ``open_connection`` so
    these tests move to ``worker/tests/`` unchanged.
    """
    connection = await asyncpg.connect(dsn)
    try:
        yield connection
    finally:
        await connection.close()


@pytest_asyncio.fixture
async def empty_db(postgres_container: str) -> AsyncIterator[str]:
    name = f"dataplane_{uuid.uuid4().hex}"
    admin_dsn = build_dsn_for(postgres_container, "/postgres")
    async with asyncpg.create_pool(dsn=admin_dsn) as pool:
        await pool.execute(f"CREATE DATABASE {name}")
        try:
            yield build_dsn_for(postgres_container, f"/{name}")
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
