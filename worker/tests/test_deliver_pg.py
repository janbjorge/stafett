"""The deliver process exits non-zero when its delivery loop dies."""

from __future__ import annotations

import asyncio
import signal
import time

import asyncpg
import pytest

from stafett_worker.main import DeliveryConnectionLostError, run_deliver
from tests.test_end_to_end_pg import settings


async def deliver_backend(dsn: str, task: asyncio.Task[None]) -> int:
    admin = await asyncpg.connect(dsn)
    try:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            assert not task.done()
            pid: int | None = await admin.fetchval(
                """
                SELECT pid FROM pg_stat_activity
                WHERE datname = current_database() AND pid <> pg_backend_pid()
                  AND query LIKE '%pgqueuer%'
                LIMIT 1
                """
            )
            if pid is not None:
                return pid
            await asyncio.sleep(0.1)
        raise AssertionError("deliver never connected")
    finally:
        await admin.close()


async def test_a_lost_connection_ends_the_process_with_an_error(dsn: str) -> None:
    task = asyncio.create_task(run_deliver(settings(dsn)))
    pid = await deliver_backend(dsn, task)
    admin = await asyncpg.connect(dsn)
    try:
        await admin.execute("SELECT pg_terminate_backend($1)", pid)
    finally:
        await admin.close()
    with pytest.raises(DeliveryConnectionLostError):
        await asyncio.wait_for(task, 15)


async def test_sigterm_ends_the_process_cleanly(dsn: str) -> None:
    task = asyncio.create_task(run_deliver(settings(dsn)))
    await deliver_backend(dsn, task)
    signal.raise_signal(signal.SIGTERM)
    await asyncio.wait_for(task, 15)
