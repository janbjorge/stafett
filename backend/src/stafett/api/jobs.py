"""``GET /jobs/{id}`` — fetch-later half of the call-now / fetch-later shape."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from stafett.api.deps import current_tenant, get_backend
from stafett.models import JobId, JobStatusResponse, TenantId
from stafett.queue import QueueBackend

router = APIRouter()


@router.get("/jobs/{job_id}", tags=["jobs"])
async def get_job(
    job_id: JobId,
    backend: QueueBackend = Depends(get_backend),
    tenant: TenantId = Depends(current_tenant),
) -> JobStatusResponse:
    job = await backend.get(tenant, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    return JobStatusResponse(
        id=job.id,
        status=job.status,
        attempts=job.attempts,
        created_at=job.created_at,
    )
