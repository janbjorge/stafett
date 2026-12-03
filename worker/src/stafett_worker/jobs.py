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
from datetime import timedelta
from typing import NewType, cast

import asyncpg
from pgqueuer import Queries
from pgqueuer.adapters.drivers.asyncpg import AsyncpgDriver
from pgqueuer.adapters.persistence import qb
from pgqueuer.domain.settings import DBSettings
from pgqueuer.domain.types import Channel
from pgqueuer.errors import DuplicateJobError

from stafett_worker.envelope import DeliveryEnvelope

DELIVERY_ENTRYPOINT = "stafett.deliver"

# Set explicitly, never from PGQUEUER_* in the environment: a customer's own
# pgqueuer may be configured there, and the channel is database-global.
ENGINE = DBSettings(db_schema="stafett", channel=Channel("stafett_ch_pgqueuer"))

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
    # A pool proxy behaves as a Connection at runtime; the driver's type only
    # names Connection.
    driver = AsyncpgDriver(cast(asyncpg.Connection, connection))
    return Queries(
        driver,
        qbe=qb.QueryBuilderEnvironment(ENGINE),
        qbq=qb.QueryQueueBuilder(ENGINE),
        qbs=qb.QuerySchedulerBuilder(ENGINE),
    )


@dataclass(frozen=True, slots=True)
class JobStore:
    pool: asyncpg.Pool

    async def enqueue(
        self,
        envelope: DeliveryEnvelope,
        *,
        delay: timedelta,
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
                    execute_after=delay,
                    dedupe_key=dedupe_key,
                    on_conflict="raise",
                )
            except DuplicateJobError as exc:
                raise DuplicateDedupeKeyError(dedupe_key or "") from exc
        return JobId(int(engine_id))
