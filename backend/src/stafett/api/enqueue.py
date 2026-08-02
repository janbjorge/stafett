"""``POST /enqueue`` — accept a job for delivery.

Thin: build the Stafett job, hand it to the queue backend, return the
call-now / fetch-later handle.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends

from stafett.api.deps import current_tenant, get_backend
from stafett.models import EnqueueRequest, EnqueueResponse, Job, TenantId
from stafett.queue import QueueBackend

router = APIRouter()


@router.post("/enqueue", status_code=202, tags=["jobs"])
async def enqueue(
    body: EnqueueRequest,
    backend: QueueBackend = Depends(get_backend),
    tenant: TenantId = Depends(current_tenant),
) -> EnqueueResponse:
    execute_after = datetime.now(UTC) + timedelta(seconds=body.delay_seconds)
    job = Job(
        tenant_id=tenant,
        callback_url=body.callback_url,
        payload=body.payload,
        headers=body.headers,
        execute_after=execute_after,
    )
    await backend.enqueue(job)
    return EnqueueResponse(
        id=job.id,
        status=job.status,
        status_url=f"/jobs/{job.id}",
    )
