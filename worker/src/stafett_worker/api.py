"""The HTTP API: the public contract (ADR 0004).

``202`` means committed: the job is in the customer's database before the
response leaves. Every other answer means nothing was queued.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Annotated, Self, cast

import asyncpg
import orjson
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Path, Request
from pydantic import (
    AnyHttpUrl,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    UrlConstraints,
    field_validator,
    model_validator,
)

from stafett_worker import __version__
from stafett_worker.envelope import DeliveryEnvelope
from stafett_worker.headers import is_framing, is_valid_name, is_valid_value
from stafett_worker.jobs import (
    DuplicateDedupeKeyError,
    JobId,
    JobNotFoundError,
    JobState,
    JobStatus,
    JobStore,
)

MAX_PAYLOAD_BYTES = 1_048_576  # 1 MiB, compact-JSON encoded
MAX_URL_LENGTH = 2048
MAX_HEADER_COUNT = 50
MAX_HEADER_VALUE_LENGTH = 4096
MAX_DEDUPE_KEY_LENGTH = 256

# What the database can throw at a write or a read when it is unreachable or
# the commit fails. Each one means the job was not queued.
DATABASE_ERRORS = (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, TimeoutError)


@dataclass(frozen=True, slots=True)
class Caller:
    name: str


ANONYMOUS = Caller("anonymous")


async def current_caller() -> Caller:
    """Who is calling. No auth in the MVP (ADR 0004).

    Opt-in auth replaces only this dependency; every route already goes
    through it.
    """
    return ANONYMOUS


def job_store(request: Request) -> JobStore:
    return cast(JobStore, request.app.state.store)


StoreDependency = Annotated[JobStore, Depends(job_store)]

Url = Annotated[
    AnyHttpUrl,
    UrlConstraints(allowed_schemes=["http", "https"], max_length=MAX_URL_LENGTH),
]


class QueueOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    delay_seconds: int = Field(
        default=0, ge=0, description="Seconds to wait before the first attempt."
    )
    dedupe_key: str | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_DEDUPE_KEY_LENGTH,
        description=(
            "While a job with this key is queued or in flight, a second "
            "enqueue with the same key answers 409."
        ),
    )


class EnqueueRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: Url = Field(description="Where Stafett POSTs the payload.")
    payload: JsonValue = Field(
        default=None, description="JSON delivered verbatim. Up to 1 MiB encoded."
    )
    body: str | None = Field(
        default=None,
        description=(
            "Text sent byte for byte (UTF-8) instead of `payload`. Up to 1 MiB. "
            "Set `content-type` in `headers`."
        ),
    )
    headers: dict[str, str] = Field(
        default_factory=dict,
        description="Headers to send. Up to 50. The caller's win over defaults.",
    )
    queue: QueueOptions = Field(default_factory=QueueOptions)

    @field_validator("payload")
    @classmethod
    def _payload_within_size(cls, value: JsonValue) -> JsonValue:
        if len(orjson.dumps(value)) > MAX_PAYLOAD_BYTES:
            raise ValueError(
                f"payload exceeds {MAX_PAYLOAD_BYTES} bytes when JSON-encoded"
            )
        return value

    @field_validator("body")
    @classmethod
    def _body_within_size(cls, value: str | None) -> str | None:
        if value is not None and len(value.encode()) > MAX_PAYLOAD_BYTES:
            raise ValueError(f"body exceeds {MAX_PAYLOAD_BYTES} bytes")
        return value

    @field_validator("headers")
    @classmethod
    def _headers_within_limits(cls, value: dict[str, str]) -> dict[str, str]:
        if len(value) > MAX_HEADER_COUNT:
            raise ValueError(f"at most {MAX_HEADER_COUNT} headers are allowed")
        if len({name.lower() for name in value}) != len(value):
            raise ValueError("header names must be unique, ignoring case")
        for name, header_value in value.items():
            if not is_valid_name(name):
                raise ValueError(f"header name {name!r} is not an HTTP token")
            if is_framing(name):
                raise ValueError(
                    f"header {name!r} frames the request; the HTTP client sets it"
                )
            if not is_valid_value(header_value):
                raise ValueError(
                    f"header {name!r} may hold only visible ASCII, space, and tab"
                )
            if len(header_value) > MAX_HEADER_VALUE_LENGTH:
                raise ValueError(
                    f"header {name!r} exceeds {MAX_HEADER_VALUE_LENGTH} bytes"
                )
        return value

    @model_validator(mode="after")
    def _payload_or_body(self) -> Self:
        if self.body is not None and "payload" in self.model_fields_set:
            raise ValueError("send payload or body, not both")
        return self


class EnqueueResponse(BaseModel):
    id: int = Field(description="The job id. Use it with GET /jobs/{id}.")
    status: JobStatus
    status_url: str


class JobStatusResponse(BaseModel):
    id: int
    status: JobStatus
    attempts: int = Field(description="Delivery attempts so far, replays included.")
    created_at: datetime

    @classmethod
    def from_state(cls, state: JobState) -> JobStatusResponse:
        return cls(
            id=state.id,
            status=state.status,
            attempts=state.attempts,
            created_at=state.created_at,
        )


class HealthResponse(BaseModel):
    status: str
    version: str


router = APIRouter(dependencies=[Depends(current_caller)])

_UNAVAILABLE = {"description": "The database is unavailable. Nothing was written."}
_NOT_FOUND = {"description": "No job with this id."}


@router.post(
    "/enqueue",
    status_code=202,
    summary="Enqueue a job",
    responses={
        409: {"description": "A job with this dedupe key is queued or in flight."},
        503: _UNAVAILABLE,
    },
)
async def enqueue(job: EnqueueRequest, store: StoreDependency) -> EnqueueResponse:
    """Queue a POST of `payload` (or `body`) to `url`, with retries.

    The answer is sent only after the job is committed. Delivery is
    at-least-once. With signing on, receivers dedupe on the `webhook-id`
    header; without it, on an id of the caller's own in `headers`.
    """
    envelope = DeliveryEnvelope.new(
        url=str(job.url), payload=job.payload, body=job.body, headers=job.headers
    )
    try:
        job_id = await store.enqueue(
            envelope,
            delay=timedelta(seconds=job.queue.delay_seconds),
            dedupe_key=job.queue.dedupe_key,
        )
    except DuplicateDedupeKeyError as exc:
        raise HTTPException(
            status_code=409, detail="dedupe key already active"
        ) from exc
    except DATABASE_ERRORS as exc:
        raise HTTPException(status_code=503, detail="database unavailable") from exc
    return EnqueueResponse(
        id=job_id, status=JobStatus.queued, status_url=f"/jobs/{job_id}"
    )


@router.get(
    "/jobs/{job_id}",
    summary="Fetch job status",
    responses={404: _NOT_FOUND, 503: _UNAVAILABLE},
)
async def get_job(
    store: StoreDependency,
    job_id: Annotated[int, Path(description="The id returned by POST /enqueue.")],
) -> JobStatusResponse:
    try:
        state = await store.get(JobId(job_id))
    except JobNotFoundError as exc:
        raise HTTPException(status_code=404, detail="job not found") from exc
    except DATABASE_ERRORS as exc:
        raise HTTPException(status_code=503, detail="database unavailable") from exc
    return JobStatusResponse.from_state(state)


@router.delete(
    "/jobs/{job_id}",
    status_code=204,
    summary="Cancel a job",
    responses={404: _NOT_FOUND, 503: _UNAVAILABLE},
)
async def cancel_job(
    store: StoreDependency,
    job_id: Annotated[int, Path(description="The id returned by POST /enqueue.")],
) -> None:
    """Cancel a job that is still queued. Best effort once delivery started."""
    try:
        await store.cancel(JobId(job_id))
    except JobNotFoundError as exc:
        raise HTTPException(status_code=404, detail="job not found") from exc
    except DATABASE_ERRORS as exc:
        raise HTTPException(status_code=503, detail="database unavailable") from exc


health_router = APIRouter()


@health_router.get("/healthz", include_in_schema=False)
async def healthz(request: Request) -> HealthResponse:
    consumer: asyncio.Task[None] | None = getattr(request.app.state, "consumer", None)
    if consumer is not None and consumer.done():
        raise HTTPException(status_code=503, detail="delivery loop stopped")
    return HealthResponse(status="ok", version=__version__)


def create_api(
    lifespan: Callable[[FastAPI], AbstractAsyncContextManager[None]] | None = None,
    *,
    serve_jobs: bool = True,
) -> FastAPI:
    app = FastAPI(
        title="Stafett",
        version=__version__,
        lifespan=lifespan,
    )
    if serve_jobs:
        app.include_router(router)
    app.include_router(health_router)
    return app
