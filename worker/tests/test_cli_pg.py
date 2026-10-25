"""The ``stafett-worker`` command, run as the container runs it."""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

import asyncpg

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
