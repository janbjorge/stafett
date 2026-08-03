"""Pydantic models at the HTTP boundary."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

import orjson
from pydantic import (
    AnyHttpUrl,
    BaseModel,
    Field,
    JsonValue,
    UrlConstraints,
    field_validator,
)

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
    model_config = {
        "json_schema_extra": {
            "examples": [
                {
                    "callback_url": "https://api.example.com/hooks/ship",
                    "payload": {"order": 42},
                    "headers": {"x-source": "checkout"},
                    "delay_seconds": 0,
                }
            ]
        }
    }

    callback_url: HttpsUrl = Field(
        description="HTTPS endpoint Stafett POSTs the signed payload to.",
    )
    payload: JsonValue = Field(
        default=None,
        description="Arbitrary JSON delivered verbatim. Up to 1 MiB encoded.",
    )
    headers: dict[str, str] = Field(
        default_factory=dict,
        description="Extra request headers to forward. Up to 50 entries.",
    )
    delay_seconds: int = Field(
        default=0,
        ge=0,
        description="Seconds to wait before the first delivery attempt.",
    )

    @field_validator("payload")
    @classmethod
    def _payload_within_size(cls, value: JsonValue) -> JsonValue:
        if len(orjson.dumps(value)) > MAX_PAYLOAD_BYTES:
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
    id: JobId = Field(description="Stable job id. Also the Standard Webhooks id.")
    status: JobStatus = Field(description="Lifecycle state, `queued` on accept.")
    status_url: str = Field(description="Relative path to poll for job status.")

    @classmethod
    def from_job(cls, job: Job) -> EnqueueResponse:
        return cls(
            id=job.id,
            status=job.status,
            status_url=f"/jobs/{job.id}",
        )


class JobStatusResponse(BaseModel):
    id: JobId = Field(description="The job id.")
    status: JobStatus = Field(
        description="One of queued, delivering, delivered, retrying, dead.",
    )
    attempts: int = Field(description="Delivery attempts made so far.")
    created_at: datetime = Field(description="When the job was enqueued (UTC).")

    @classmethod
    def from_job(cls, job: Job) -> JobStatusResponse:
        return cls(
            id=job.id,
            status=job.status,
            attempts=job.attempts,
            created_at=job.created_at,
        )


class HealthResponse(BaseModel):
    status: str = Field(description="Always `ok` when the process is serving.")
    version: str = Field(description="Running Stafett version.")
