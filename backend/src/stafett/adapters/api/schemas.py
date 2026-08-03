"""Pydantic models at the HTTP boundary."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from pydantic import AnyHttpUrl, BaseModel, Field, JsonValue, UrlConstraints

from stafett.domain.jobs.models import Job, JobId, JobStatus

HttpsUrl = Annotated[AnyHttpUrl, UrlConstraints(allowed_schemes=["https"])]


class EnqueueRequest(BaseModel):
    callback_url: HttpsUrl
    payload: JsonValue = None
    headers: dict[str, str] = Field(default_factory=dict)
    delay_seconds: int = Field(default=0, ge=0)


class EnqueueResponse(BaseModel):
    id: JobId
    status: JobStatus
    status_url: str

    @classmethod
    def from_job(cls, job: Job) -> EnqueueResponse:
        return cls(
            id=job.id,
            status=job.status,
            status_url=f"/jobs/{job.id}",
        )


class JobStatusResponse(BaseModel):
    id: JobId
    status: JobStatus
    attempts: int
    created_at: datetime

    @classmethod
    def from_job(cls, job: Job) -> JobStatusResponse:
        return cls(
            id=job.id,
            status=job.status,
            attempts=job.attempts,
            created_at=job.created_at,
        )


class HealthResponse(BaseModel):
    status: str
    version: str
