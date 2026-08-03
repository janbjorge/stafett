"""Pydantic models at the HTTP boundary."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from pydantic import (
    AnyHttpUrl,
    BaseModel,
    Field,
    JsonValue,
    UrlConstraints,
    field_validator,
)
from pydantic_core import to_json

from stafett.domain.jobs.models import Job, JobId, JobStatus

# App-level job-size contract: what Stafett will store and deliver. A coarser
# whole-body cap belongs at the edge (nginx/Fly) — see ADR 0011.
MAX_PAYLOAD_BYTES = 1_048_576  # 1 MiB, compact-JSON encoded
MAX_CALLBACK_URL_LENGTH = 2048
MAX_HEADER_COUNT = 50
MAX_HEADER_VALUE_LENGTH = 4096

HttpsUrl = Annotated[
    AnyHttpUrl,
    UrlConstraints(allowed_schemes=["https"], max_length=MAX_CALLBACK_URL_LENGTH),
]


class EnqueueRequest(BaseModel):
    callback_url: HttpsUrl
    payload: JsonValue = None
    headers: dict[str, str] = Field(default_factory=dict)
    delay_seconds: int = Field(default=0, ge=0)

    @field_validator("payload")
    @classmethod
    def _payload_within_size(cls, value: JsonValue) -> JsonValue:
        if len(to_json(value)) > MAX_PAYLOAD_BYTES:
            raise ValueError(
                f"payload exceeds {MAX_PAYLOAD_BYTES} bytes when JSON-encoded"
            )
        return value

    @field_validator("headers")
    @classmethod
    def _headers_within_limits(cls, value: dict[str, str]) -> dict[str, str]:
        if len(value) > MAX_HEADER_COUNT:
            raise ValueError(f"at most {MAX_HEADER_COUNT} headers are allowed")
        for name, header_value in value.items():
            if len(header_value) > MAX_HEADER_VALUE_LENGTH:
                raise ValueError(
                    f"header {name!r} exceeds "
                    f"{MAX_HEADER_VALUE_LENGTH} bytes"
                )
        return value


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
