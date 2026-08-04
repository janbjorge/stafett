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


class DuplicateDedupeKeyError(Exception):
    """Another job with this dedupe key is already queued or in flight."""

    def __init__(self, dedupe_key: str) -> None:
        self.dedupe_key = dedupe_key
        super().__init__(f"dedupe key {dedupe_key!r} is already active")


class UnsafeCallbackUrlError(Exception):
    """The callback URL would reach a private, local, or otherwise unsafe target."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)
