"""Jobs in the customer's database, through pgqueuer's own queries (ADR 0004).

Stafett owns no job state: the engine row and its append-only log are the
job.

Connections handed to pgqueuer carry no JSON codec. pgqueuer passes JSON to
asyncpg already encoded as text, and a jsonb codec would encode it again,
storing the headers column as a JSON string that ``pgq failed`` cannot read.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass
from typing import NewType

import asyncpg
from pgqueuer import Queries
from pgqueuer.domain.settings import DBSettings, Durability
from pgqueuer.domain.types import Channel
from pgqueuer.errors import DuplicateJobError

from stafett_worker.envelope import DeliveryEnvelope

DELIVERY_ENTRYPOINT = "stafett.deliver"

# Every setting is explicit, never from PGQUEUER_* in the environment: a
# customer's own pgqueuer may be configured there, and the channel is
# database-global.
ENGINE = DBSettings(
    prefix="",
    db_schema="stafett",
    channel=Channel("stafett_ch_pgqueuer"),
    function="fn_pgqueuer_changed",
    statistics_table="pgqueuer_statistics",
    queue_status_type="pgqueuer_status",
    queue_table="pgqueuer",
    queue_table_log="pgqueuer_log",
    trigger="tg_pgqueuer_changed",
    schedules_table="pgqueuer_schedules",
    durability=Durability.durable,
)

JobId = NewType("JobId", int)


class JobStatus(enum.StrEnum):
    queued = "queued"


class DuplicateDedupeKeyError(Exception):
    def __init__(self, dedupe_key: str) -> None:
        super().__init__(f"dedupe key {dedupe_key!r} is already active")
        self.dedupe_key = dedupe_key


def engine_queries(
    connection: asyncpg.Connection | asyncpg.pool.PoolConnectionProxy,
) -> Queries:
    return Queries.from_asyncpg_connection(connection, ENGINE)


@dataclass(frozen=True, slots=True)
class JobStore:
    pool: asyncpg.Pool

    async def enqueue(
        self,
        envelope: DeliveryEnvelope,
        *,
        dedupe_key: str | None,
    ) -> JobId:
        """Write the queue row and its ``queued`` log row, and commit.

        Returns only after the commit, so the caller can answer ``202``.
        """
        async with self.pool.acquire() as connection, connection.transaction():
            try:
                [engine_id] = await engine_queries(connection).enqueue(
                    DELIVERY_ENTRYPOINT,
                    envelope.encode(),
                    dedupe_key=dedupe_key,
                    on_conflict="raise",
                )
            except DuplicateJobError as exc:
                raise DuplicateDedupeKeyError(dedupe_key or "") from exc
        return JobId(int(engine_id))
