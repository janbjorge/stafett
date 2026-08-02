"""HTTP input adapter for enqueue and status operations."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from stafett.adapters.api.deps import JobServiceDependency, TenantDependency
from stafett.adapters.api.schemas import (
    EnqueueRequest,
    EnqueueResponse,
    JobStatusResponse,
)
from stafett.domain.jobs.errors import JobNotFoundError
from stafett.domain.jobs.models import EnqueueJob, JobId

router = APIRouter(tags=["jobs"])


@router.post("/enqueue", status_code=202)
async def enqueue(
    body: EnqueueRequest,
    service: JobServiceDependency,
    tenant: TenantDependency,
) -> EnqueueResponse:
    job = await service.enqueue(
        tenant,
        EnqueueJob(
            callback_url=str(body.callback_url),
            payload=body.payload,
            headers=body.headers,
            delay_seconds=body.delay_seconds,
        ),
    )
    return EnqueueResponse.from_job(job)


@router.get("/jobs/{job_id}")
async def get_job(
    job_id: JobId,
    service: JobServiceDependency,
    tenant: TenantDependency,
) -> JobStatusResponse:
    try:
        job = await service.get(tenant, job_id)
    except JobNotFoundError as exc:
        raise HTTPException(status_code=404, detail="job not found") from exc
    return JobStatusResponse.from_job(job)
