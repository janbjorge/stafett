"""Fabricate the queue-engine state a job would have, for Postgres tests.

Status and attempts are no longer columns Stafett writes: they are derived from
pgqueuer's queue and log tables. Seeding a job in a given state therefore means
writing what the engine would have written, which is what this does. Each
helper mirrors one transition in ``pgqueuer.core.qm``:

* enqueue writes a queue row plus a ``queued`` log row with no traceback
* a retry keeps the queue row and adds a ``queued`` log row *with* a traceback
* a hold (``on_failure="hold"``) sets the queue row to ``failed`` and logs it
* success and cancellation delete the queue row and log the terminal status
"""

from __future__ import annotations

from typing import Protocol

import asyncpg

from stafett.adapters.persistence import JobQueries
from stafett.adapters.queue.envelope import DeliveryEnvelope
from stafett.adapters.queue.pgqueuer_backend import DELIVERY_ENTRYPOINT
from stafett.domain.jobs.models import Job, JobStatus


class SupportsSql(Protocol):
    async def execute(self, query: str, *args: object) -> object: ...

    async def fetchrow(self, query: str, *args: object) -> asyncpg.Record | None: ...

    async def fetchval(self, query: str, *args: object) -> object: ...


async def seed_job(
    connection: SupportsSql,
    job: Job,
    *,
    status: JobStatus = JobStatus.queued,
    attempts: int = 0,
    last_status_code: int | None = None,
    last_latency_ms: int | None = None,
) -> int:
    """Insert a ledger row and the engine state that puts it in ``status``.

    ``attempts`` is how many attempts have already been made, which the view
    counts from the log. Returns the engine job id.
    """
    engine_id = await connection.fetchval(
        """
        INSERT INTO pgqueuer (priority, status, entrypoint, payload)
        VALUES (0, 'queued', $1, $2)
        RETURNING id
        """,
        DELIVERY_ENTRYPOINT,
        DeliveryEnvelope.from_job(job).encode(),
    )
    assert isinstance(engine_id, int)
    await JobQueries(connection).insert(job, engine_job_id=engine_id)
    await _log(connection, engine_id, "queued")

    # A job is only "retrying" once an attempt has actually failed, so that
    # status implies at least one retry row whatever the caller asked for.
    if status is JobStatus.retrying:
        retries = max(attempts, 1)
    else:
        retries = max(attempts - 1, 0)
    for _ in range(retries):
        await _log(connection, engine_id, "queued", error="retrying")

    match status:
        case JobStatus.queued | JobStatus.retrying:
            pass
        case JobStatus.delivering:
            await _set_queue_status(connection, engine_id, "picked")
        case JobStatus.dead:
            await _set_queue_status(connection, engine_id, "failed")
            await _log(connection, engine_id, "failed", error="failed")
        case JobStatus.delivered:
            await _drop_queue_row(connection, engine_id)
            await _log(connection, engine_id, "successful")
        case JobStatus.canceled:
            await _drop_queue_row(connection, engine_id)
            await _log(connection, engine_id, "canceled")

    if last_status_code is not None or last_latency_ms is not None:
        await connection.execute(
            """
            UPDATE stafett_jobs
            SET last_status_code = $2, last_latency_ms = $3
            WHERE id = $1
            """,
            job.id,
            last_status_code,
            last_latency_ms,
        )
    return engine_id


async def log_attempt(
    connection: SupportsSql,
    engine_id: int,
    *,
    status: str = "queued",
    error: str | None = "retrying",
) -> None:
    """Add one attempt to a job's history, as the engine would."""
    await _log(connection, engine_id, status, error=error)


async def _log(
    connection: SupportsSql,
    engine_id: int,
    status: str,
    *,
    error: str | None = None,
) -> None:
    # The connection routes jsonb through orjson (ADR 0015), so this goes in as
    # a dict; pre-encoding it would land a JSON string in the column.
    traceback: dict[str, object] | None = (
        None
        if error is None
        else {
            "job_id": engine_id,
            "exception_type": "DeliveryExhaustedError",
            "exception_message": error,
            "traceback": "",
            "additional_context": {"reason": error},
        }
    )
    await connection.execute(
        """
        INSERT INTO pgqueuer_log (job_id, status, entrypoint, priority, traceback)
        VALUES ($1, $2, $3, 0, $4)
        """,
        engine_id,
        status,
        DELIVERY_ENTRYPOINT,
        traceback,
    )


async def _set_queue_status(
    connection: SupportsSql, engine_id: int, status: str
) -> None:
    await connection.execute(
        "UPDATE pgqueuer SET status = $2 WHERE id = $1", engine_id, status
    )


async def _drop_queue_row(connection: SupportsSql, engine_id: int) -> None:
    await connection.execute("DELETE FROM pgqueuer WHERE id = $1", engine_id)
