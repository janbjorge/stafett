"""pgqueuer's own worker and operator CLI work against schema ``stafett``.

Operators replay, cancel, and inspect with these tools (ADR 0004), so they
must work with nothing more than ``PGQUEUER_SCHEMA`` and ``PGQUEUER_CHANNEL``.
"""

from __future__ import annotations

import json
from datetime import timedelta

from pgqueuer import PgQueuer
from pgqueuer.adapters.drivers.asyncpg import AsyncpgDriver
from pgqueuer.adapters.persistence.queries import Queries
from pgqueuer.domain.models import Job
from pgqueuer.domain.settings import DBSettings
from pgqueuer.types import JobId, QueueExecutionMode

from tests.dataplane.conftest import pgq, pgqueuer_connection


async def enqueue(dsn: str, dedupe_key: str | None = None) -> JobId:
    async with pgqueuer_connection(dsn) as connection:
        [job_id] = await Queries(AsyncpgDriver(connection)).enqueue(
            "stafett.deliver", b"{}", dedupe_key=dedupe_key
        )
    return job_id


async def drain(dsn: str, *, fail: bool) -> list[JobId]:
    seen: list[JobId] = []
    async with pgqueuer_connection(dsn) as connection:
        pgqueuer = PgQueuer.from_asyncpg_connection(connection)

        @pgqueuer.entrypoint("stafett.deliver", on_failure="hold")
        async def deliver(job: Job) -> None:
            seen.append(job.id)
            if fail:
                raise RuntimeError("destination down")

        await pgqueuer.qm.run(
            mode=QueueExecutionMode.drain,
            dequeue_timeout=timedelta(milliseconds=100),
            log_aggregation_interval=timedelta(0),
        )
    return seen


async def job_status(dsn: str, job_id: JobId) -> str | None:
    async with pgqueuer_connection(dsn) as connection:
        status: str | None = await connection.fetchval(
            """
            SELECT status::TEXT FROM stafett.pgqueuer WHERE id = $1
            """,
            job_id,
        )
    return status


async def test_stock_worker_runs_a_job_enqueued_into_stafett(
    stafett_db: str, stafett_settings: DBSettings
) -> None:
    job_id = await enqueue(stafett_db)
    assert await drain(stafett_db, fail=False) == [job_id]
    assert await job_status(stafett_db, job_id) is None


async def test_pgq_failed_and_requeue_replay_a_held_job(
    stafett_db: str, stafett_settings: DBSettings
) -> None:
    job_id = await enqueue(stafett_db)
    await drain(stafett_db, fail=True)
    assert await job_status(stafett_db, job_id) == "failed"

    code, output = await pgq(stafett_db, "failed", "--json")
    assert code == 0, output
    assert [job["id"] for job in json.loads(output)] == [job_id]

    code, output = await pgq(stafett_db, "requeue", str(job_id))
    assert code == 0, output
    assert await job_status(stafett_db, job_id) == "queued"


async def test_requeue_fails_while_a_job_with_the_same_dedupe_key_is_active(
    stafett_db: str, stafett_settings: DBSettings
) -> None:
    dead_id = await enqueue(stafett_db, "order-1")
    await drain(stafett_db, fail=True)
    assert await job_status(stafett_db, dead_id) == "failed"
    newer_id = await enqueue(stafett_db, "order-1")

    code, output = await pgq(stafett_db, "requeue", str(dead_id))
    assert code != 0
    assert "pgqueuer_unique_dedupe_key" in output, output
    assert await job_status(stafett_db, dead_id) == "failed"
    assert await job_status(stafett_db, newer_id) == "queued"

    assert await drain(stafett_db, fail=False) == [newer_id]
    code, output = await pgq(stafett_db, "requeue", str(dead_id))
    assert code == 0, output
    assert await job_status(stafett_db, dead_id) == "queued"


async def test_pgq_stale_lists_a_picked_job_with_an_old_heartbeat(
    stafett_db: str, stafett_settings: DBSettings
) -> None:
    job_id = await enqueue(stafett_db)
    async with pgqueuer_connection(stafett_db) as connection:
        # Stands in for a worker that died mid-attempt.
        await connection.execute(
            """
            UPDATE stafett.pgqueuer
            SET status = 'picked', heartbeat = now() - INTERVAL '1 hour'
            WHERE id = $1
            """,
            job_id,
        )

    code, output = await pgq(stafett_db, "stale", "--json")
    assert code == 0, output
    assert [job["id"] for job in json.loads(output)] == [job_id]
