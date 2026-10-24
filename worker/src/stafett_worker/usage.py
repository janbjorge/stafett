"""The usage meter and the replica heartbeat, both in ``stafett`` (ADR 0002).

Counts are kept in process and flushed every few seconds with an additive
upsert, so replicas add to the same bucket rows. A crash loses at most one
flush interval, which undercounts: we never overstate what is owed.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import asyncpg

from stafett_worker import __version__
from stafett_worker.delivery import Disposition, Outcome
from stafett_worker.settings import Role

_log = logging.getLogger(__name__)

BUCKET = timedelta(minutes=5)
BUCKET_ORIGIN = datetime(2000, 1, 1, tzinfo=UTC)
FLUSH_INTERVAL = timedelta(seconds=10)


def bucket_start(at: datetime) -> datetime:
    """``date_bin('5 minutes', at, '2000-01-01 00:00:00+00')``, in Python.

    The application clock, a known deviation from ADR 0006: the counter is
    aggregated before any row exists. Skew moves an attempt across a
    boundary, never changes a total.
    """
    return at - (at - BUCKET_ORIGIN) % BUCKET


@dataclass(slots=True)
class Counts:
    attempts: int = 0
    delivered: int = 0
    retried: int = 0
    dead: int = 0
    delivered_bytes: int = 0

    def add(self, other: Counts) -> None:
        self.attempts += other.attempts
        self.delivered += other.delivered
        self.retried += other.retried
        self.dead += other.dead
        self.delivered_bytes += other.delivered_bytes


@dataclass(slots=True)
class UsageMeter:
    now: Callable[[], datetime] = lambda: datetime.now(UTC)
    pending: dict[datetime, Counts] = field(default_factory=dict)

    def record(self, outcome: Outcome) -> None:
        counts = self.pending.setdefault(bucket_start(self.now()), Counts())
        counts.attempts += 1
        counts.delivered_bytes += outcome.sent_bytes
        match outcome.disposition:
            case Disposition.delivered:
                counts.delivered += 1
            case Disposition.retry:
                counts.retried += 1
            case Disposition.dead:
                counts.dead += 1

    async def flush(self, pool: asyncpg.Pool) -> None:
        flushing, self.pending = self.pending, {}
        if not flushing:
            return
        starts = sorted(flushing)
        try:
            await pool.execute(
                """
                INSERT INTO stafett.usage AS u
                    (bucket_start, attempts, delivered, retried, dead, delivered_bytes)
                SELECT * FROM unnest(
                    $1::TIMESTAMPTZ[], $2::BIGINT[], $3::BIGINT[],
                    $4::BIGINT[], $5::BIGINT[], $6::BIGINT[]
                )
                ON CONFLICT ON CONSTRAINT usage_pkey DO UPDATE SET
                    attempts = u.attempts + EXCLUDED.attempts,
                    delivered = u.delivered + EXCLUDED.delivered,
                    retried = u.retried + EXCLUDED.retried,
                    dead = u.dead + EXCLUDED.dead,
                    delivered_bytes = u.delivered_bytes + EXCLUDED.delivered_bytes,
                    updated_at = now()
                """,
                starts,
                [flushing[s].attempts for s in starts],
                [flushing[s].delivered for s in starts],
                [flushing[s].retried for s in starts],
                [flushing[s].dead for s in starts],
                [flushing[s].delivered_bytes for s in starts],
            )
        except BaseException:
            # Kept for the next flush rather than lost.
            for start, counts in flushing.items():
                self.pending.setdefault(start, Counts()).add(counts)
            raise


@dataclass(frozen=True, slots=True)
class Heartbeat:
    """One row per running process, so the report can count replicas."""

    role: Role
    id: str = field(default_factory=lambda: str(uuid.uuid4()))

    async def beat(self, pool: asyncpg.Pool) -> None:
        await pool.execute(
            """
            INSERT INTO stafett.workers (id, role, version) VALUES ($1, $2, $3)
            ON CONFLICT ON CONSTRAINT workers_pkey DO UPDATE SET seen_at = now()
            """,
            self.id,
            self.role.value,
            __version__,
        )

    async def leave(self, pool: asyncpg.Pool) -> None:
        await pool.execute(
            """
            DELETE FROM stafett.workers WHERE id = $1
            """,
            self.id,
        )


async def keep_house(
    pool: asyncpg.Pool,
    heartbeat: Heartbeat,
    meter: UsageMeter | None,
    interval: timedelta = FLUSH_INTERVAL,
) -> None:
    """Beat and flush until cancelled; a database hiccup only logs.

    On cancel it flushes once more and removes its heartbeat, so a clean
    shutdown loses no counts and stops counting as a replica at once.
    """
    try:
        while True:
            try:
                await heartbeat.beat(pool)
                if meter is not None:
                    await meter.flush(pool)
            except Exception:
                _log.warning("usage flush failed; retrying", exc_info=True)
            await asyncio.sleep(interval.total_seconds())
    finally:
        try:
            if meter is not None:
                await meter.flush(pool)
            await heartbeat.leave(pool)
        except Exception:
            _log.warning("final usage flush failed", exc_info=True)
