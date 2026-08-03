"""Job-domain failures. HTTP adapters translate these at the boundary."""

from __future__ import annotations

from stafett.domain.jobs.models import JobId


class JobNotFoundError(Exception):
    def __init__(self, job_id: JobId) -> None:
        self.job_id = job_id
        super().__init__(f"Job {job_id} not found")


class CallbackDeliveryError(Exception):
    """The callback transport could not complete a request."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)
