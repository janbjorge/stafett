"""The ``stafett-worker`` command, run as the container runs it."""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

import asyncpg

from stafett_worker.schema import REQUIRED_TABLES

STAFETT_WORKER = Path(sys.executable).parent / "stafett-worker"


async def run(env: dict[str, str], *args: str) -> tuple[int, str]:
    process = await asyncio.create_subprocess_exec(
        STAFETT_WORKER,
        *args,
        env={"PATH": os.environ["PATH"], **env},
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    stdout, _ = await asyncio.wait_for(process.communicate(), timeout=60)
    assert process.returncode is not None
    return process.returncode, stdout.decode()


async def test_setup_installs_the_schema(empty_dsn: str) -> None:
    code, output = await run({"DATABASE_URL": empty_dsn}, "setup")

    assert code == 0, output
    connection = await asyncpg.connect(empty_dsn)
    try:
        assert await connection.fetchval(
            """
            SELECT to_regclass('stafett.pgqueuer') IS NOT NULL
               AND to_regclass('stafett.pgqueuer_log') IS NOT NULL
            """
        )
    finally:
        await connection.close()


async def test_the_role_is_the_command_not_the_environment(empty_dsn: str) -> None:
    # STAFETT_ROLE is gone (2026-11-03): an install that still sets it gets
    # usage, not a process it did not ask for.
    code, output = await run({"DATABASE_URL": empty_dsn, "STAFETT_ROLE": "enqueue"})

    assert code != 0
    assert "{enqueue,deliver,setup}" in output


async def test_setup_ignores_pgqueuer_environment(empty_dsn: str) -> None:
    code, output = await run(
        {
            "DATABASE_URL": empty_dsn,
            "PGQUEUER_DURABILITY": "volatile",
            "PGQUEUER_QUEUE_TABLE": "renamed_queue",
        },
        "setup",
    )

    assert code == 0, output
    connection = await asyncpg.connect(empty_dsn)
    try:
        assert await connection.fetchval(
            """
            SELECT relpersistence = 'p' FROM pg_class
            WHERE oid = to_regclass('stafett.pgqueuer')
            """
        )
        for table in REQUIRED_TABLES:
            assert await connection.fetchval("SELECT to_regclass($1)", table), table
    finally:
        await connection.close()
