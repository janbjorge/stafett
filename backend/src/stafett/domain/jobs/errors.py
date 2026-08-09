"""Job-domain failures. HTTP adapters translate these at the boundary."""

from __future__ import annotations

from stafett.domain.jobs.models import JobId


class JobNotFoundError(Exception):
    def __init__(self, job_id: JobId) -> None:
        self.job_id = job_id
        super().__init__(f"Job {job_id} not found")


class JobNotReplayableError(Exception):
    """Replay was requested for a job that is not in the dead-letter queue.

    Raised when the guarded requeue matches no row, which also covers the race
    where a concurrent replay already moved the job back onto the queue.
    """

    def __init__(self, job_id: JobId) -> None:
        self.job_id = job_id
        super().__init__(f"Job {job_id} is not in the dead-letter queue")


class CallbackDeliveryError(Exception):
    """The callback transport could not complete a request."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


class DeliveryExhaustedError(Exception):
    """A job has no delivery attempts left and belongs in the dead-letter queue.

    Raised out of the worker's entrypoint so the queue engine sees a terminal
    failure: with ``on_failure="hold"`` that parks the job as ``failed`` with
    its request intact, which is what a replay needs and what the DLQ lists.
    Returning normally would tell the engine the delivery succeeded.
    """

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


class DuplicateDedupeKeyError(Exception):
    """Another job with this dedupe key is already queued or in flight."""

    def __init__(self, dedupe_key: str) -> None:
        self.dedupe_key = dedupe_key
        super().__init__(f"dedupe key {dedupe_key!r} is already active")


class EnqueueRateLimitedError(Exception):
    """The tenant exceeded its enqueue rate limit (ADR 0030)."""

    def __init__(self, *, limit: int, retry_after_seconds: int) -> None:
        self.limit = limit
        self.retry_after_seconds = retry_after_seconds
        super().__init__(f"enqueue rate limit of {limit} per minute exceeded")


class EnqueueBacklogFullError(Exception):
    """The tenant is at its cap of undelivered jobs (ADR 0030)."""

    def __init__(self, *, limit: int) -> None:
        self.limit = limit
        super().__init__(f"backlog cap of {limit} undelivered jobs reached")


class UnsafeUrlError(Exception):
    """The URL would reach a private, local, or otherwise unsafe target."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)
