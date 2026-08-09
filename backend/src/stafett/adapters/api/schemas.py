"""Pydantic models at the HTTP boundary."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

import orjson
from pydantic import (
    AnyHttpUrl,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    UrlConstraints,
    field_validator,
)

from stafett.domain.jobs.headers import (
    RESERVED_HEADER_PREFIXES,
    is_denied,
    is_reserved,
)
from stafett.domain.jobs.models import (
    MAX_DEDUPE_KEY_LENGTH,
    MAX_PRIORITY,
    MIN_PRIORITY,
    Job,
    JobId,
    JobStatus,
)
from stafett.domain.jobs.views import JobState
from stafett.domain.schedules.models import (
    MAX_CRON_EXPRESSION_LENGTH,
    MAX_SCHEDULE_NAME_LENGTH,
    Schedule,
    ScheduleId,
)

# App-level job-size contract: what Stafett will store and deliver. A coarser
# whole-body cap belongs at the edge (nginx/Fly) — see ADR 0011.
MAX_PAYLOAD_BYTES = 1_048_576  # 1 MiB, compact-JSON encoded
MAX_URL_LENGTH = 2048
MAX_HEADER_COUNT = 50
MAX_HEADER_VALUE_LENGTH = 4096


def _validated_forward_headers(value: dict[str, str]) -> dict[str, str]:
    if len(value) > MAX_HEADER_COUNT:
        raise ValueError(f"at most {MAX_HEADER_COUNT} headers are allowed")
    for name, header_value in value.items():
        # Both header rules run before the size check: a header we will never
        # forward should fail for the reason it will never be forwarded, not
        # for how long it happens to be.
        if is_reserved(name):
            raise ValueError(
                f"header {name!r} uses a reserved prefix "
                f"({', '.join(f'{p}*' for p in RESERVED_HEADER_PREFIXES)})"
            )
        if is_denied(name):
            raise ValueError(
                f"header {name!r} is not forwardable (client-IP or transport header)"
            )
        if len(header_value) > MAX_HEADER_VALUE_LENGTH:
            raise ValueError(f"header {name!r} exceeds {MAX_HEADER_VALUE_LENGTH} bytes")
    return value


HttpsUrl = Annotated[
    AnyHttpUrl,
    UrlConstraints(allowed_schemes=["https"], max_length=MAX_URL_LENGTH),
]


class QueueOptions(BaseModel):
    """How Stafett schedules and claims the job (ADR 0028)."""

    model_config = ConfigDict(extra="forbid")

    delay_seconds: int = Field(
        default=0,
        ge=0,
        description="Seconds to wait before the first delivery attempt.",
    )
    priority: int = Field(
        default=0,
        ge=MIN_PRIORITY,
        le=MAX_PRIORITY,
        description=(
            "Higher values are claimed before lower ones. Defaults to 0; "
            f"allowed range is {MIN_PRIORITY}..{MAX_PRIORITY}."
        ),
    )
    dedupe_key: str | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_DEDUPE_KEY_LENGTH,
        description=(
            "Optional uniqueness key. While a job with this key is queued or "
            "in flight, a second enqueue with the same key returns 409."
        ),
    )


class ScheduleQueueOptions(BaseModel):
    """Queue policy applied to each job a schedule enqueues."""

    model_config = ConfigDict(extra="forbid")

    priority: int = Field(
        default=0,
        ge=MIN_PRIORITY,
        le=MAX_PRIORITY,
        description="Priority applied to each enqueued job.",
    )


class EnqueueRequest(BaseModel):
    model_config = {
        "extra": "forbid",
        "json_schema_extra": {
            "examples": [
                {
                    "url": "https://api.example.com/hooks/ship",
                    "payload": {"order": 42},
                    "headers": {"x-source": "checkout"},
                    "queue": {
                        "delay_seconds": 0,
                        "priority": 0,
                    },
                }
            ]
        },
    }

    url: HttpsUrl = Field(
        description=(
            "HTTPS destination Stafett POSTs the payload to. Your app or a "
            "third-party API; pass remote auth in `headers` when needed."
        ),
    )
    payload: JsonValue = Field(
        default=None,
        description="Arbitrary JSON delivered verbatim. Up to 1 MiB encoded.",
    )
    headers: dict[str, str] = Field(
        default_factory=dict,
        description="Extra request headers to forward. Up to 50 entries.",
    )
    queue: QueueOptions = Field(
        default_factory=QueueOptions,
        description="Queue policy: delay, priority, and dedupe.",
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
        return _validated_forward_headers(value)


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
        description=("One of queued, delivering, delivered, retrying, dead, canceled."),
    )
    attempts: int = Field(description="Delivery attempts made so far.")
    created_at: datetime = Field(description="When the job was enqueued (UTC).")

    @classmethod
    def from_state(cls, job: JobState) -> JobStatusResponse:
        return cls(
            id=job.id,
            status=job.status,
            attempts=job.attempts,
            created_at=job.created_at,
        )


class HealthResponse(BaseModel):
    status: str = Field(description="Always `ok` when the process is serving.")
    version: str = Field(description="Running Stafett version.")


class CreateScheduleRequest(BaseModel):
    model_config = {
        "extra": "forbid",
        "json_schema_extra": {
            "examples": [
                {
                    "name": "nightly-cleanup",
                    "cron_expression": "0 3 * * *",
                    "url": "https://api.example.com/hooks/cleanup",
                    "payload": {"task": "cleanup"},
                    "queue": {"priority": 0},
                }
            ]
        },
    }

    name: str = Field(
        min_length=1,
        max_length=MAX_SCHEDULE_NAME_LENGTH,
        description="Operator-facing label for the schedule.",
    )
    cron_expression: str = Field(
        min_length=1,
        max_length=MAX_CRON_EXPRESSION_LENGTH,
        description="Five-field cron expression (minute hour day month weekday).",
    )
    url: HttpsUrl = Field(
        description=(
            "HTTPS destination Stafett POSTs to on each fire. Your app or a "
            "third-party API."
        ),
    )
    payload: JsonValue = Field(
        default=None,
        description="Arbitrary JSON delivered verbatim. Up to 1 MiB encoded.",
    )
    headers: dict[str, str] = Field(
        default_factory=dict,
        description="Extra request headers to forward. Up to 50 entries.",
    )
    queue: ScheduleQueueOptions = Field(
        default_factory=ScheduleQueueOptions,
        description="Queue policy applied to each fire.",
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
        return _validated_forward_headers(value)


class ScheduleResponse(BaseModel):
    id: ScheduleId = Field(description="Stable schedule id.")
    name: str
    cron_expression: str
    url: str
    queue: ScheduleQueueOptions
    enabled: bool
    next_run_at: datetime
    last_enqueued_at: datetime | None
    created_at: datetime

    @classmethod
    def from_schedule(cls, schedule: Schedule) -> ScheduleResponse:
        return cls(
            id=schedule.id,
            name=schedule.name,
            cron_expression=schedule.cron_expression,
            url=schedule.url,
            queue=ScheduleQueueOptions(priority=schedule.priority),
            enabled=schedule.enabled,
            next_run_at=schedule.next_run_at,
            last_enqueued_at=schedule.last_enqueued_at,
            created_at=schedule.created_at,
        )
