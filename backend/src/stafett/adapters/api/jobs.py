"""HTTP input adapter for enqueue and status operations."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Path

from stafett.adapters.api.deps import (
    JobServiceDependency,
    TenantDependency,
    bearer_scheme,
)
from stafett.adapters.api.schemas import (
    EnqueueRequest,
    EnqueueResponse,
    JobStatusResponse,
)
from stafett.domain.jobs.errors import (
    DuplicateDedupeKeyError,
    JobNotFoundError,
    UnsafeCallbackUrlError,
)
from stafett.domain.jobs.models import EnqueueJob, JobId

router = APIRouter(tags=["jobs"], dependencies=[Depends(bearer_scheme)])

_UNAUTHORIZED_RESPONSE = {
    "description": "Missing, invalid, or revoked bearer token.",
    "content": {"application/json": {"example": {"detail": "missing bearer token"}}},
}


@router.post(
    "/enqueue",
    status_code=202,
    summary="Enqueue a job",
    response_description="The job was accepted and will be delivered at least once.",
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
                "A job with this `dedupe_key` is already queued or in flight."
            ),
            "content": {
                "application/json": {"example": {"detail": "dedupe key already active"}}
            },
        },
        422: {
            "description": (
                "The request body failed validation, or `callback_url` targets a "
                "private or unsafe network."
            ),
        },
    },
)
async def enqueue(
    body: EnqueueRequest,
    service: JobServiceDependency,
    tenant: TenantDependency,
) -> EnqueueResponse:
    """Accept a job for delivery.

    Stafett stores the job and POSTs your `payload` to `callback_url` with
    retries, exponential backoff, and Standard Webhooks signing. Delivery is
    **at-least-once**, so your handler must be idempotent. Poll `status_url` to
    follow the outcome.
    """
    try:
        job = await service.enqueue(
            tenant,
            EnqueueJob(
                callback_url=str(body.callback_url),
                payload=body.payload,
                headers=body.headers,
                delay_seconds=body.delay_seconds,
                priority=body.priority,
                dedupe_key=body.dedupe_key,
            ),
        )
    except UnsafeCallbackUrlError as exc:
        raise HTTPException(status_code=422, detail=exc.reason) from exc
    except DuplicateDedupeKeyError as exc:
        raise HTTPException(
            status_code=409,
            detail="dedupe key already active",
        ) from exc
    return EnqueueResponse.from_job(job)


@router.get(
    "/jobs/{job_id}",
    summary="Fetch job status",
    response_description="The current status and attempt count for the job.",
    responses={
        401: _UNAUTHORIZED_RESPONSE,
        404: {
            "description": "No job with this id for the calling tenant.",
            "content": {"application/json": {"example": {"detail": "job not found"}}},
        },
    },
)
async def get_job(
    service: JobServiceDependency,
    tenant: TenantDependency,
    job_id: JobId = Path(description="The job id returned by `POST /enqueue`."),
) -> JobStatusResponse:
    """Report where a previously enqueued job is in its lifecycle.

    This is the fetch-later half of the call-now, fetch-later contract: enqueue
    returns immediately, and this endpoint reports `queued`, `delivering`,
    `delivered`, `retrying`, `dead`, or `canceled`.
    """
    try:
        job = await service.get(tenant, job_id)
    except JobNotFoundError as exc:
        raise HTTPException(status_code=404, detail="job not found") from exc
    return JobStatusResponse.from_job(job)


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
