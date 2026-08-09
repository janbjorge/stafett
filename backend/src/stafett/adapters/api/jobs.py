"""HTTP input adapter for enqueue and status operations."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response
from sse_starlette.sse import EventSourceResponse

from stafett.adapters.api.deps import (
    JobEventsDependency,
    JobServiceDependency,
    TenantDependency,
    bearer_scheme,
)
from stafett.adapters.api.schemas import (
    EnqueueRequest,
    EnqueueResponse,
    JobStatusResponse,
)
from stafett.adapters.events import SSE_MEDIA_TYPE, JobChanged, JobEventBroker
from stafett.domain.billing import BillingPastDueError, FreePlanExhaustedError
from stafett.domain.jobs.errors import (
    DuplicateDedupeKeyError,
    EnqueueBacklogFullError,
    EnqueueRateLimitedError,
    JobNotFoundError,
    UnsafeUrlError,
)
from stafett.domain.jobs.models import (
    HOP_HEADER,
    MAX_DELIVERY_HOPS,
    EnqueueJob,
    JobId,
    JobStatus,
    TenantId,
)
from stafett.domain.jobs.ports.input import JobServicePort
from stafett.domain.jobs.views import JobState

router = APIRouter(tags=["jobs"], dependencies=[Depends(bearer_scheme)])

# A job in one of these states will never move again, so the stream says so and
# closes instead of holding a connection open forever.
TERMINAL_STATUSES = frozenset({JobStatus.delivered, JobStatus.dead, JobStatus.canceled})

# How long a stream waits for a change notification before re-reading the job
# anyway. The change feed is a hint, not a delivery guarantee — a notification is
# dropped when a subscriber falls behind (see ``adapters.events``) — so a slow
# reconcile is what makes the terminal state unmissable.
RECONCILE_SECONDS = 15.0

# Interval used when there is no change feed at all (the fully in-memory app).
# Then this is the stream's only clock, so it has to be short enough to look
# live.
POLL_SECONDS = 1.0

_UNAUTHORIZED_RESPONSE = {
    "description": "Missing, invalid, or revoked bearer token.",
    "content": {"application/json": {"example": {"detail": "missing bearer token"}}},
}


@router.post(
    "/enqueue",
    status_code=202,
    summary="Enqueue a job",
    response_description=(
        "The job was accepted and will be delivered, typically exactly once "
        "and retried when an attempt cannot be verified."
    ),
    responses={
        202: {
            "content": {
                "application/json": {
                    "example": {
                        "id": "018f3b7c-6c4a-7b32-9f21-2c0a5e4d9b11",
                        "status": "queued",
                        "status_url": "/jobs/018f3b7c-6c4a-7b32-9f21-2c0a5e4d9b11",
                    }
                }
            }
        },
        401: _UNAUTHORIZED_RESPONSE,
        409: {
            "description": (
                "A job with this `queue.dedupe_key` is already queued or in flight."
            ),
            "content": {
                "application/json": {"example": {"detail": "dedupe key already active"}}
            },
        },
        422: {
            "description": (
                "The request body failed validation, `url` targets a private "
                "or unsafe network, a forwarded header uses a reserved prefix "
                "(`stafett-*`, `webhook-*`), or the enqueue is more than "
                f"{MAX_DELIVERY_HOPS} delivery hops from its origin "
                "(a circular enqueue chain, see the `stafett-hops` header)."
            ),
        },
        402: {
            "description": (
                "The tenant has an outstanding balance that could not be "
                "charged. Jobs already accepted keep delivering; new ones "
                "resume once the balance is settled."
            ),
            "content": {
                "application/json": {
                    "example": {
                        "detail": (
                            "an outstanding balance of $2.50 could not be "
                            "charged; settle it to enqueue again"
                        )
                    }
                }
            },
        },
        429: {
            "description": (
                "The tenant is over its enqueue rate limit, its cap of "
                "undelivered jobs, or the free plan's monthly delivery "
                "attempts. Rate-limited responses carry a `Retry-After` "
                "header in seconds; a full backlog clears as jobs deliver, "
                "die, or are canceled, and the free cap clears when the month "
                "rolls over."
            ),
            "content": {
                "application/json": {
                    "example": {
                        "detail": "enqueue rate limit of 60 per minute exceeded"
                    }
                }
            },
        },
    },
)
async def enqueue(
    request: Request,
    body: EnqueueRequest,
    service: JobServiceDependency,
    tenant: TenantDependency,
) -> EnqueueResponse:
    """Accept a job for delivery.

    Stafett stores the job and POSTs your `payload` to `url` with
    retries, exponential backoff, and Standard Webhooks signing. Delivery is
    typically exactly once; an attempt that cannot be verified is retried
    rather than dropped (**at-least-once**), so destinations must tolerate
    repeats. Poll `status_url` to follow the outcome.

    Every delivery carries a `stafett-hops` header. If your handler
    enqueues follow-up work, forward that header: chains keep working, while
    an accidental enqueue loop is cut off after a few hops (422).
    """
    hop = _next_hop(request)
    if hop > MAX_DELIVERY_HOPS:
        raise HTTPException(
            status_code=422,
            detail=(
                f"delivery chain too deep: this enqueue is {hop} hops from "
                f"its origin and the limit is {MAX_DELIVERY_HOPS}; this "
                "usually means a handler is re-enqueueing what it received"
            ),
        )
    try:
        job = await service.enqueue(
            tenant,
            EnqueueJob(
                url=str(body.url),
                payload=body.payload,
                headers=body.headers,
                delay_seconds=body.queue.delay_seconds,
                priority=body.queue.priority,
                dedupe_key=body.queue.dedupe_key,
                hop=hop,
            ),
        )
    except UnsafeUrlError as exc:
        raise HTTPException(status_code=422, detail=exc.reason) from exc
    except DuplicateDedupeKeyError as exc:
        raise HTTPException(
            status_code=409,
            detail="dedupe key already active",
        ) from exc
    except EnqueueRateLimitedError as exc:
        raise HTTPException(
            status_code=429,
            detail=str(exc),
            headers={"retry-after": str(exc.retry_after_seconds)},
        ) from exc
    except EnqueueBacklogFullError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except FreePlanExhaustedError as exc:
        # 429 rather than 402: the free plan is a cap, not an unpaid invoice.
        # It clears on its own when the month rolls over.
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except BillingPastDueError as exc:
        raise HTTPException(status_code=402, detail=str(exc)) from exc
    return EnqueueResponse.from_job(job)


def _next_hop(request: Request) -> int:
    """Chain depth for this enqueue: one past the delivery that triggered it.

    The header is only present when the caller sits inside a delivery handler
    and forwarded it (ADR 0032). Absent, negative, or unparsable values mean
    a fresh chain; being forgiving here can only under-count, and the cap is
    a loop guard rather than an accounting invariant.
    """
    raw = request.headers.get(HOP_HEADER)
    if raw is None:
        return 0
    try:
        hops = int(raw)
    except ValueError:
        return 0
    return hops + 1 if hops >= 0 else 0


@router.get(
    "/jobs/{job_id}",
    summary="Fetch job status",
    response_model=JobStatusResponse,
    response_description="The current status and attempt count for the job.",
    responses={
        200: {
            "content": {
                SSE_MEDIA_TYPE: {
                    "schema": {
                        "type": "string",
                        "description": (
                            "Server-Sent Events. A `status` event carrying the "
                            "same JSON body as the plain response, repeated on "
                            "every change, then a final `end` event."
                        ),
                        "example": (
                            "event: status\n"
                            'data: {"id":"018f3b7c-6c4a-7b32-9f21-2c0a5e4d9b11",'
                            '"status":"retrying","attempts":1,'
                            '"created_at":"2026-08-03T16:00:00Z"}\n\n'
                            "event: end\ndata: delivered\n\n"
                        ),
                    }
                },
            }
        },
        401: _UNAUTHORIZED_RESPONSE,
        404: {
            "description": "No job with this id for the calling tenant.",
            "content": {"application/json": {"example": {"detail": "job not found"}}},
        },
    },
)
async def get_job(
    request: Request,
    service: JobServiceDependency,
    tenant: TenantDependency,
    events: JobEventsDependency,
    job_id: JobId = Path(description="The job id returned by `POST /enqueue`."),
) -> Response | JobStatusResponse:
    """Report where a previously enqueued job is in its lifecycle.

    This is the fetch-later half of the call-now, fetch-later contract: enqueue
    returns immediately, and this endpoint reports `queued`, `delivering`,
    `delivered`, `retrying`, `dead`, or `canceled`.

    Send `Accept: text/event-stream` to follow the job instead of polling it. The
    stream opens with a `status` event holding exactly the body you would have
    got from a plain request, pushes another on every change, and finishes with
    an `end` event once the job reaches a terminal state — so one request covers
    both "what is it now" and "tell me when it moves". Close the connection when
    `end` arrives; `EventSource` clients should call `close()` there, or the
    browser reconnects and is told the same terminal state again.
    """
    try:
        job = await service.get(tenant, job_id)
    except JobNotFoundError as exc:
        # Resolved before any streaming starts, so an unknown job is a plain 404
        # rather than an error frame inside a 200 stream.
        raise HTTPException(status_code=404, detail="job not found") from exc

    if not _wants_event_stream(request):
        return JobStatusResponse.from_state(job)
    return EventSourceResponse(job_status_stream(request, service, tenant, job, events))


def _wants_event_stream(request: Request) -> bool:
    """Whether the client explicitly asked to be promoted to a stream.

    Explicitly: a wildcard ``Accept`` (what curl and most clients send by
    default) must keep getting JSON, so nothing that exists today changes
    behaviour. ``EventSource`` sends the exact type, so browsers opt in for free.
    """
    offered = request.headers.get("accept", "")
    return any(
        part.split(";", 1)[0].strip() == SSE_MEDIA_TYPE for part in offered.split(",")
    )


async def job_status_stream(
    request: Request,
    service: JobServicePort,
    tenant: TenantId,
    job: JobState,
    events: JobEventBroker | None,
) -> AsyncIterator[dict[str, str]]:
    """Push this job's status until it reaches a terminal state.

    The change feed only wakes the stream up; the status itself is always re-read
    through the service, so what a client sees is committed state and never a
    notification that raced the write it describes.
    """
    async with _subscription(events) as queue:
        last = JobStatusResponse.from_state(job)
        yield _status_event(last)
        if job.status in TERMINAL_STATUSES:
            yield _end_event(job.status)
            return

        idle = RECONCILE_SECONDS if queue is not None else POLL_SECONDS
        while not await request.is_disconnected():
            await _wait_for_change(queue, tenant, job.id, idle)
            try:
                job = await service.get(tenant, job.id)
            except JobNotFoundError:
                return

            current = JobStatusResponse.from_state(job)
            if current == last:
                continue
            last = current
            yield _status_event(current)
            if job.status in TERMINAL_STATUSES:
                yield _end_event(job.status)
                return


@asynccontextmanager
async def _subscription(
    events: JobEventBroker | None,
) -> AsyncIterator[asyncio.Queue[JobChanged] | None]:
    """Subscribe when there is a change feed, and yield ``None`` when there is not."""
    if events is None:
        yield None
        return
    async with events.subscribe() as queue:
        yield queue


async def _wait_for_change(
    queue: asyncio.Queue[JobChanged] | None,
    tenant: TenantId,
    job_id: JobId,
    idle: float,
) -> None:
    """Block until this job is reported changed, or until ``idle`` elapses.

    Other jobs in the same tenant share the feed, so their notifications are
    skipped without extending the wait: the deadline is absolute.
    """
    if queue is None:
        await asyncio.sleep(idle)
        return

    loop = asyncio.get_running_loop()
    deadline = loop.time() + idle
    while True:
        remaining = deadline - loop.time()
        if remaining <= 0:
            return
        try:
            event = await asyncio.wait_for(queue.get(), remaining)
        except TimeoutError:
            return
        if event.tenant_id == tenant and event.job_id == job_id:
            return


def _status_event(status: JobStatusResponse) -> dict[str, str]:
    return {"event": "status", "data": status.model_dump_json()}


def _end_event(status: JobStatus) -> dict[str, str]:
    return {"event": "end", "data": str(status)}


@router.delete(
    "/jobs/{job_id}",
    status_code=204,
    summary="Cancel a job",
    response_description=(
        "Best-effort cancel accepted. The job is ``canceled`` when it was still "
        "queued; if delivery already started, the attempt continues."
    ),
    responses={
        401: _UNAUTHORIZED_RESPONSE,
        404: {
            "description": "No job with this id for the calling tenant.",
            "content": {"application/json": {"example": {"detail": "job not found"}}},
        },
    },
)
async def delete_job(
    service: JobServiceDependency,
    tenant: TenantDependency,
    job_id: JobId = Path(description="The job id returned by `POST /enqueue`."),
) -> None:
    """Cancel a job that has not started delivery.

    Best-effort: if the job is still ``queued``, it becomes ``canceled`` and is
    removed from the delivery queue. If delivery has already started or the job
    is finished, this returns success without stopping in-flight work. Poll
    ``GET /jobs/{id}`` to see the outcome.
    """
    try:
        await service.delete(tenant, job_id)
    except JobNotFoundError as exc:
        raise HTTPException(status_code=404, detail="job not found") from exc
