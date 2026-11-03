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
from typing import Annotated, cast

import asyncpg
from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Path, Request
from pydantic import AnyHttpUrl, BaseModel, Field, UrlConstraints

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

MAX_PAYLOAD_BYTES = 1_048_576  # 1 MiB of request body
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


OPTION_HEADERS = frozenset(
    {"stafett-url", "stafett-delay-seconds", "stafett-dedupe-key"}
)
FORWARD_PREFIX = "stafett-header-"


class InvalidEnqueueError(Exception):
    """The request breaks a limit; answered ``422`` before any write."""


async def read_payload(request: Request) -> str:
    # Counted while streaming, so an oversized body is never held whole.
    raw = bytearray()
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > MAX_PAYLOAD_BYTES:
            raise InvalidEnqueueError(f"payload exceeds {MAX_PAYLOAD_BYTES} bytes")
    try:
        return raw.decode()
    except UnicodeDecodeError as exc:
        raise InvalidEnqueueError("payload is not valid UTF-8") from exc


def forward_headers(request: Request) -> dict[str, str]:
    """The headers to send: each ``Stafett-Header-<name>``, and ``Content-Type``.

    A ``Stafett-*`` header that is neither an option nor a forward is refused,
    so a typo cannot silently drop an option.
    """
    forward: dict[str, str] = {}
    options: set[str] = set()
    for name, value in request.headers.items():
        if name.startswith(FORWARD_PREFIX):
            name = name.removeprefix(FORWARD_PREFIX)
            if name in forward:
                raise InvalidEnqueueError(f"header {name!r} is repeated")
            forward[name] = value
        elif name.startswith("stafett-"):
            if name not in OPTION_HEADERS:
                raise InvalidEnqueueError(f"unknown header {name!r}")
            if name in options:
                raise InvalidEnqueueError(f"header {name!r} is repeated")
            options.add(name)
    content_type = request.headers.get("content-type")
    if content_type is not None:
        if "content-type" in forward:
            raise InvalidEnqueueError(
                "set content-type once: Content-Type or Stafett-Header-Content-Type"
            )
        forward["content-type"] = content_type

    if len(forward) > MAX_HEADER_COUNT:
        raise InvalidEnqueueError(f"at most {MAX_HEADER_COUNT} headers are allowed")
    for name, value in forward.items():
        if not is_valid_name(name):
            raise InvalidEnqueueError(f"header name {name!r} is not an HTTP token")
        if is_framing(name):
            raise InvalidEnqueueError(
                f"header {name!r} frames the request; the HTTP client sets it"
            )
        if not is_valid_value(value):
            raise InvalidEnqueueError(
                f"header {name!r} may hold only visible ASCII, space, and tab"
            )
        if len(value) > MAX_HEADER_VALUE_LENGTH:
            raise InvalidEnqueueError(
                f"header {name!r} exceeds {MAX_HEADER_VALUE_LENGTH} bytes"
            )
    return forward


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
    openapi_extra={
        "requestBody": {
            "description": "Sent byte for byte. UTF-8, up to 1 MiB.",
            "content": {"*/*": {"schema": {"type": "string"}}},
        }
    },
)
async def enqueue(
    request: Request,
    store: StoreDependency,
    url: Annotated[
        Url, Header(alias="stafett-url", description="Where Stafett POSTs the body.")
    ],
    delay_seconds: Annotated[
        int,
        Header(
            alias="stafett-delay-seconds",
            ge=0,
            description="Seconds to wait before the first attempt.",
        ),
    ] = 0,
    dedupe_key: Annotated[
        str | None,
        Header(
            alias="stafett-dedupe-key",
            min_length=1,
            max_length=MAX_DEDUPE_KEY_LENGTH,
            description=(
                "While a job with this key is queued or in flight, a second "
                "enqueue with the same key answers 409."
            ),
        ),
    ] = None,
) -> EnqueueResponse:
    """Queue a POST of the request body to `Stafett-Url`, with retries.

    The body is sent as given, with the request's `Content-Type`. Each
    `Stafett-Header-<name>` is sent as `<name>`; up to 50.

    The answer is sent only after the job is committed. Delivery is
    at-least-once. With signing on, receivers dedupe on the `webhook-id`
    header; without it, on an id of the caller's own.
    """
    try:
        headers = forward_headers(request)
        payload = await read_payload(request)
    except InvalidEnqueueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    envelope = DeliveryEnvelope.new(url=str(url), payload=payload, headers=headers)
    try:
        job_id = await store.enqueue(
            envelope,
            delay=timedelta(seconds=delay_seconds),
            dedupe_key=dedupe_key,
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
