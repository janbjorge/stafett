"""Per-attempt delivery history, read out of ``pgqueuer_log``.

The engine writes a log row for every attempt it runs, so Stafett keeps no
attempt table of its own. Two shapes of row count as an attempt: a terminal one
(``successful``, ``exception``, ``failed``) and a retry, which the engine
records as ``queued`` with a traceback attached. The ``queued`` rows written by
enqueue and by requeue carry no traceback, which is what separates them.

What the log cannot hold is the HTTP detail. ``additional_context`` is built by
pgqueuer, the only part of it a handler influences is a free-text ``reason``,
and success rows have no traceback at all. So an attempt's status code and
latency come from the ledger, which keeps the latest attempt's -- meaning a
job's final attempt carries them and earlier ones do not.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

import asyncpg

from stafett.domain.jobs.delivery import DeliveryAttempt, DeliveryDisposition
from stafett.domain.jobs.models import JobId
from stafett.domain.jobs.ports.output import AttemptHistoryPort

_DISPOSITIONS = {
    "successful": DeliveryDisposition.delivered,
    "exception": DeliveryDisposition.dead,
    "failed": DeliveryDisposition.dead,
    "queued": DeliveryDisposition.retry,
}


class SupportsAttemptSql(Protocol):
    async def fetch(self, query: str, *args: object) -> list[asyncpg.Record]: ...


@dataclass(frozen=True, slots=True)
class AttemptQueries:
    connection: SupportsAttemptSql

    async def list_for_job(self, job_id: JobId) -> Sequence[DeliveryAttempt]:
        """Attempt history for one job, oldest first, as the detail page shows."""
        rows = await self.connection.fetch(
            """
            SELECT
                l.created,
                l.status::text AS status,
                l.traceback->>'exception_message' AS message,
                l.traceback->'additional_context'->>'reason' AS reason,
                j.last_status_code,
                j.last_latency_ms
            FROM stafett_jobs j
            JOIN pgqueuer_log l ON l.job_id = j.engine_job_id
            WHERE j.id = $1
              AND (
                  l.status IN ('successful', 'exception', 'failed')
                  OR (l.status = 'queued' AND l.traceback IS NOT NULL)
              )
            ORDER BY l.created, l.id
            """,
            job_id,
        )
        return [
            _attempt_from_record(job_id, row, number, final=number == len(rows))
            for number, row in enumerate(rows, start=1)
        ]


def _attempt_from_record(
    job_id: JobId,
    row: asyncpg.Record,
    number: int,
    *,
    final: bool,
) -> DeliveryAttempt:
    return DeliveryAttempt(
        job_id=job_id,
        attempt=number,
        disposition=_DISPOSITIONS.get(row["status"], DeliveryDisposition.retry),
        # Only the final attempt has these; see the module docstring.
        status_code=row["last_status_code"] if final else None,
        error=row["reason"] or row["message"],
        latency_ms=(row["last_latency_ms"] if final else None) or 0,
        response_snippet=None,
        created_at=row["created"],
    )


class PgAttemptHistory(AttemptHistoryPort):
    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def list_for_job(self, job_id: JobId) -> Sequence[DeliveryAttempt]:
        async with self._pool.acquire() as connection:
            return await AttemptQueries(connection).list_for_job(job_id)
