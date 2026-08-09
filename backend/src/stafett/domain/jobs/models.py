"""Pure job domain types.

No Pydantic, FastAPI, httpx2, Postgres, or queue-engine types belong here.
"""

from __future__ import annotations

import enum
import re
import secrets
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import NewType

JobId = NewType("JobId", uuid.UUID)
TenantId = NewType("TenantId", str)

# A tenant id leaves the building: it is sent verbatim to every destination as
# TENANT_HEADER (ADR 0035). So it is minted, never chosen -- an account's email
# or company name must not be able to become one. The human-facing name for an
# account is separate and stays inside.
TENANT_ID_PREFIX = "ten_"
TENANT_ID_DIGITS = 12
TENANT_ID_PATTERN = re.compile(rf"^{TENANT_ID_PREFIX}[0-9a-f]{{{TENANT_ID_DIGITS}}}$")

# The single tenant every pre-alpha deployment runs as, until sign-up exists to
# mint real ones. Shaped like a minted id so nothing downstream has to special
# case it.
DEFAULT_TENANT_ID = TenantId(f"{TENANT_ID_PREFIX}{'0' * TENANT_ID_DIGITS}")


def new_job_id() -> JobId:
    return JobId(uuid.uuid4())


def new_tenant_id() -> TenantId:
    """Mint an opaque public tenant id."""
    return TenantId(f"{TENANT_ID_PREFIX}{secrets.token_hex(TENANT_ID_DIGITS // 2)}")


def is_public_tenant_id(value: str) -> bool:
    """Whether a value is safe to publish to a delivery destination."""
    return TENANT_ID_PATTERN.match(value) is not None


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

# Stable per-tenant attribution carried on every delivery (ADR 0035) so a
# destination operator can name the sender in an abuse report and block one
# tenant rather than all of Stafett. The value is the tenant id itself, which
# is safe to publish only because TenantId is minted opaque -- see above.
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
    # Status and attempts are derived, not stored: pgqueuer owns both, and the
    # Postgres adapter reads them back through the stafett_job_state view.
    status: JobStatus = JobStatus.queued
    # Attempts across the job's whole life, replays included. Counted from
    # pgqueuer_log, which is append-only, so this only ever climbs.
    attempts: int = 0
    # Attempts spent in the current delivery cycle, which is what the retry
    # budget is measured against: a replayed job is an operator deliberately
    # granting another full set of retries, not one that has burned them. Set
    # from the engine's own per-row counter, which requeue resets.
    cycle_attempts: int = 0
    created_at: datetime = field(default_factory=utcnow)
    execute_after: datetime = field(default_factory=utcnow)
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
    def engine_dedupe_key(self) -> str:
        """Key passed to the queue engine on the first enqueue of this job."""
        return self.dedupe_key if self.dedupe_key is not None else str(self.id)
