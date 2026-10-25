"""The delivery policy: retry decision, backoff, and reasons (ADR 0003).

Pure on purpose: no I/O library is imported here (ADR 0007 rule 2), and
``tests/test_architecture.py`` keeps it that way.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass
from datetime import timedelta


class Disposition(enum.StrEnum):
    delivered = "delivered"
    retry = "retry"
    dead = "dead"


class Failure(enum.StrEnum):
    """Why an attempt never got an HTTP status. The value is the reason string."""

    timeout = "timeout"
    connect_error = "connect error"
    unsafe_url = "unsafe url"
    unknown_envelope_version = "unknown envelope version"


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
class Outcome:
    disposition: Disposition
    status_code: int | None = None
    failure: Failure | None = None
    retry_delay: timedelta | None = None
    # Body bytes this attempt put on the wire; 0 when it never left. The
    # deferred usage meter counts these (ADR 0002).
    sent_bytes: int = 0

    @property
    def reason(self) -> str:
        """The fixed string ``pgqueuer_log``, ``pgq``, and the API show."""
        if self.failure is not None:
            return self.failure.value
        return f"HTTP {self.status_code}"


class DeliveryDeadError(Exception):
    """A job is out of attempts and belongs in the dead-letter queue.

    Raised out of the entrypoint: with ``on_failure="hold"`` pgqueuer parks
    the job as ``failed`` with its request intact, which is what a replay
    needs. Returning normally would tell pgqueuer the delivery succeeded.
    """

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def is_retryable(status_code: int | None) -> bool:
    return status_code is None or status_code == 429 or 500 <= status_code < 600
