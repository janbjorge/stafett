"""FastAPI dependencies for job input ports and tenant context."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request

from stafett.domain.jobs.models import TenantId
from stafett.domain.jobs.ports.input import JobServicePort

DEFAULT_TENANT: TenantId = TenantId("default")


def get_job_service(request: Request) -> JobServicePort:
    service: JobServicePort = request.app.state.job_service
    return service


def current_tenant() -> TenantId:
    # Replaced by API-key auth before the shared free tier is public.
    return DEFAULT_TENANT


JobServiceDependency = Annotated[JobServicePort, Depends(get_job_service)]
TenantDependency = Annotated[TenantId, Depends(current_tenant)]
