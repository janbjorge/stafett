"""Pure callback-delivery outcomes and retry policy."""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from stafett.domain.jobs.models import JobId, utcnow


@dataclass(frozen=True, slots=True)
class CallbackResult:
    status_code: int
    body_snippet: str | None = None
    # Bytes of request body this attempt put on the wire, which is what the
    # data fee counts (ADR 0039). Carried from the transport rather than
    # recomputed from the payload: a retried message sends its body again, and
    # the meter has to count the resend.
    request_bytes: int = 0


class DeliveryDisposition(enum.StrEnum):
    delivered = "delivered"
    retry = "retry"
    dead = "dead"


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    max_attempts: int = 5
    initial_delay: timedelta = timedelta(seconds=1)
    max_delay: timedelta = timedelta(minutes=5)
    multiplier: float = 2.0

    def delay_for(self, attempt: int) -> timedelta:
        if attempt < 1:
            raise ValueError("attempt must be at least 1")
        return min(
            self.initial_delay * (self.multiplier ** (attempt - 1)),
            self.max_delay,
        )


@dataclass(frozen=True, slots=True)
class DeliveryOutcome:
    disposition: DeliveryDisposition
    attempt: int
    status_code: int | None
    error: str | None
    latency_ms: int
    response_snippet: str | None
    retry_delay: timedelta | None = None
    # Metered payload for this attempt (ADR 0039). Zero when the request never
    # went out, so an unsafe URL or a refused connection costs an attempt and
    # no data.
    delivered_bytes: int = 0


@dataclass(frozen=True, slots=True)
class DeliveryAttempt:
    job_id: JobId
    attempt: int
    disposition: DeliveryDisposition
    status_code: int | None
    error: str | None
    latency_ms: int
    response_snippet: str | None
    created_at: datetime = field(default_factory=utcnow)


def is_retryable(status_code: int | None) -> bool:
    """Return whether a transport failure or HTTP response should be retried."""
    return status_code is None or status_code == 429 or 500 <= status_code < 600
