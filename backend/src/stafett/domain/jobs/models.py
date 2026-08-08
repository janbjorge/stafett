"""Pure job domain types.

No Pydantic, FastAPI, httpx2, Postgres, or queue-engine types belong here.
"""

from __future__ import annotations

import enum
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import NewType

JobId = NewType("JobId", uuid.UUID)
TenantId = NewType("TenantId", str)


def new_job_id() -> JobId:
    return JobId(uuid.uuid4())


def utcnow() -> datetime:
    return datetime.now(UTC)


class JobStatus(enum.StrEnum):
    queued = "queued"
    delivering = "delivering"
    delivered = "delivered"
    retrying = "retrying"
    dead = "dead"
    canceled = "canceled"


# Matches pgqueuer's claim order (higher first). Keep the band narrow so a
# misconfigured client cannot park forever ahead of everyone else.
MIN_PRIORITY = -100
MAX_PRIORITY = 100
MAX_DEDUPE_KEY_LENGTH = 256

# Delivery chain depth (ADR 0032). Every outbound delivery carries
# HOP_HEADER; an enqueue that arrives with it is one hop deeper than the
# delivery that triggered it, and depth beyond MAX_DELIVERY_HOPS is rejected
# so an accidental enqueue loop cannot run away. No "x-" prefix: RFC 6648
# deprecated it, and Standard Webhooks / Stripe / Svix all ship bare names.
HOP_HEADER = "stafett-hops"
MAX_DELIVERY_HOPS = 3

# Opaque, stable per-tenant attribution carried on every delivery (ADR 0034)
# so a destination operator can name the sender in an abuse report and block
# one tenant rather than all of Stafett. The value is derived in the HTTP
# adapter; the domain only owns the name.
TENANT_HEADER = "stafett-tenant"


@dataclass(frozen=True, slots=True)
class EnqueueJob:
    url: str
    payload: object = None
    headers: Mapping[str, str] = field(default_factory=dict)
    delay_seconds: int = 0
    priority: int = 0
    dedupe_key: str | None = None
    # Chain depth (ADR 0032): 0 when enqueued from outside Stafett.
    hop: int = 0


@dataclass(frozen=True, slots=True)
class RecentEnqueues:
    """How much a tenant enqueued inside the rate window (ADR 0030)."""

    count: int
    oldest_at: datetime | None


@dataclass(frozen=True, slots=True)
class Job:
    tenant_id: TenantId
    url: str
    payload: object = None
    headers: Mapping[str, str] = field(default_factory=dict)
    id: JobId = field(default_factory=new_job_id)
    status: JobStatus = JobStatus.queued
    attempts: int = 0
    created_at: datetime = field(default_factory=utcnow)
    execute_after: datetime = field(default_factory=utcnow)
    # Attempts already spent before the current queue entry. A DLQ replay
    # creates a fresh queue entry whose counter restarts at 1, so the offset is
    # what keeps attempt numbers monotonic and stops a replay from overwriting
    # earlier rows in the delivery log.
    attempt_offset: int = 0
    priority: int = 0
    # Client-supplied uniqueness key while the job is queued/delivering.
    # When unset the engine dedupes on ``str(id)`` so a replay can still
    # re-enqueue with a qualified key.
    dedupe_key: str | None = None
    # Delivery chain depth (ADR 0032), carried on every outbound POST as
    # HOP_HEADER so a handler that enqueues from inside a delivery can be
    # stopped before it loops.
    hop: int = 0

    @property
    def is_replayable(self) -> bool:
        return self.status is JobStatus.dead

    @property
    def cycle_attempts(self) -> int:
        """Attempts spent within the current delivery cycle.

        ``attempts`` is absolute so the delivery log stays append-only across
        replays, but the retry budget has to be per-cycle: a replayed job is an
        operator deliberately granting another full set of retries, not a job
        that has already burned them.
        """
        return self.attempts - self.attempt_offset

    @property
    def engine_dedupe_key(self) -> str:
        """Key passed to the queue engine on the first enqueue of this job."""
        return self.dedupe_key if self.dedupe_key is not None else str(self.id)
