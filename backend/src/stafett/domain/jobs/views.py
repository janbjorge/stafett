"""Read projections for the control plane.

These are query-side shapes, distinct from the write-side ``Job`` aggregate:
the dashboard needs joins and aggregates that no single entity owns. They stay
pure frozen dataclasses so paging arithmetic and health classification are
testable without a database.

None of these carry job payloads, callback headers, or signing material. The
dashboard must never be able to display them.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from stafett.domain.jobs.models import JobId, JobStatus, TenantId

# Delivery success below this is degraded; below the second, failing. Chosen to
# match the reference design's green / amber / red endpoint rows.
HEALTHY_DELIVERY_RATE = 99.0
DEGRADED_DELIVERY_RATE = 90.0

# Sparkline bars are sized by CSS class, not an inline style, so their heights
# come in fixed steps. Also the minimum height a non-empty bucket renders at.
SPARKLINE_STEP = 5


class Health(StrEnum):
    green = "green"
    amber = "amber"
    red = "red"


@dataclass(frozen=True, slots=True)
class JobState:
    """What one job currently is, for status reads and replay decisions.

    The read-side counterpart to the write-side ``Job``. It carries no body and
    no callback headers -- those live in the queue entry, which is deleted once
    delivery succeeds, so nothing that outlives a job can promise them.
    """

    id: JobId
    tenant_id: TenantId
    url: str
    status: JobStatus
    attempts: int
    created_at: datetime
    updated_at: datetime
    last_status_code: int | None = None
    last_latency_ms: int | None = None

    @property
    def is_replayable(self) -> bool:
        return self.status is JobStatus.dead


@dataclass(frozen=True, slots=True)
class JobSummary:
    """One row of the jobs ledger."""

    id: JobId
    url: str
    status: JobStatus
    attempts: int
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class DeadJob:
    """One row of the dead-letter queue, with its final failure reason."""

    id: JobId
    url: str
    attempts: int
    last_error: str | None
    died_at: datetime


@dataclass(frozen=True, slots=True)
class QueueMetrics:
    """The four-up metric strip on the overview."""

    queued: int = 0
    retrying: int = 0
    dead: int = 0
    delivered_24h: int = 0


@dataclass(frozen=True, slots=True)
class StatusCounts:
    """Per-status counts backing the ledger's filter chips."""

    counts: Mapping[JobStatus, int] = field(default_factory=dict)

    @property
    def total(self) -> int:
        return sum(self.counts.values())

    def of(self, status: JobStatus) -> int:
        return self.counts.get(status, 0)


@dataclass(frozen=True, slots=True)
class EndpointHealth:
    """Delivery success and latency for one callback host."""

    host: str
    delivered: int
    total: int
    dead: int
    p50_latency_ms: int | None

    @property
    def delivered_rate(self) -> float:
        return 100.0 if self.total == 0 else self.delivered / self.total * 100.0

    @property
    def health(self) -> Health:
        if self.dead > 0 or self.delivered_rate < DEGRADED_DELIVERY_RATE:
            return Health.red
        if self.delivered_rate < HEALTHY_DELIVERY_RATE:
            return Health.amber
        return Health.green


@dataclass(frozen=True, slots=True)
class ThroughputBucket:
    """One bar of the throughput sparkline."""

    start: datetime
    count: int


@dataclass(frozen=True, slots=True)
class Throughput:
    buckets: Sequence[ThroughputBucket] = field(default_factory=tuple)

    @property
    def peak(self) -> int:
        return max((bucket.count for bucket in self.buckets), default=0)

    def height_percent(self, bucket: ThroughputBucket) -> int:
        """Bar height as a percentage of the window's peak.

        Non-zero traffic keeps a visible floor so a quiet-but-alive minute is
        distinguishable from a dead one.
        """
        if self.peak == 0 or bucket.count == 0:
            return 0
        return max(SPARKLINE_STEP, round(bucket.count / self.peak * 100))

    def height_step(self, bucket: ThroughputBucket) -> int:
        """Bar height snapped to a discrete step.

        The template picks a CSS class from this rather than writing an inline
        ``style`` attribute, which the Content-Security-Policy forbids. At a
        48px-tall sparkline the quantisation is invisible.
        """
        percent = self.height_percent(bucket)
        return round(percent / SPARKLINE_STEP) * SPARKLINE_STEP


@dataclass(frozen=True, slots=True)
class JobPage:
    """A slice of the jobs ledger plus the arithmetic its footer needs."""

    items: Sequence[JobSummary]
    total: int
    limit: int
    offset: int

    @property
    def has_prev(self) -> bool:
        return self.offset > 0

    @property
    def has_next(self) -> bool:
        return self.offset + len(self.items) < self.total

    @property
    def prev_offset(self) -> int:
        return max(0, self.offset - self.limit)

    @property
    def next_offset(self) -> int:
        return self.offset + self.limit

    @property
    def range_start(self) -> int:
        """First row number, 1-based. Zero when the page is empty."""
        return 0 if not self.items else self.offset + 1

    @property
    def range_end(self) -> int:
        return self.offset + len(self.items)


@dataclass(frozen=True, slots=True)
class DeadLetterPage:
    items: Sequence[DeadJob]
    total: int
