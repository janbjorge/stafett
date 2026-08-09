"""FastAPI dependencies for job input ports and tenant context."""

from __future__ import annotations

from typing import Annotated, cast

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPBearer

from stafett.adapters.events import JobEventBroker
from stafett.domain.auth import ApiTokenService
from stafett.domain.jobs.models import DEFAULT_TENANT_ID, TenantId
from stafett.domain.jobs.ports.input import JobServicePort
from stafett.domain.schedules.ports import ScheduleServicePort

DEFAULT_TENANT: TenantId = DEFAULT_TENANT_ID

# Documents the bearer scheme in OpenAPI (the "Authorize" button in the
# explorer). ``auto_error=False`` keeps this purely descriptive: the actual
# check stays in ``current_tenant`` so enforcement is decided by the
# composition root, not the presence of a header.
bearer_scheme = HTTPBearer(
    auto_error=False,
    scheme_name="StafettApiToken",
    description="Tenant API token issued in the control plane, e.g. `stf_…`.",
)


def get_job_service(request: Request) -> JobServicePort:
    service: JobServicePort = request.app.state.job_service
    return service


def get_schedule_service(request: Request) -> ScheduleServicePort:
    service = getattr(request.app.state, "schedule_service", None)
    if service is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="schedules are not configured",
        )
    return cast(ScheduleServicePort, service)


def get_job_events(request: Request) -> JobEventBroker | None:
    """Return the change feed, or ``None`` when this app has no listener.

    Absent rather than fatal: the fully in-memory app has no Postgres to listen
    to, and the streaming half of ``GET /jobs/{id}`` degrades to polling instead
    of disappearing.
    """
    broker = getattr(request.app.state, "job_events", None)
    return broker if isinstance(broker, JobEventBroker) else None


async def current_tenant(request: Request) -> TenantId:
    """Resolve the calling tenant from its bearer token.

    Enforcement is decided by the composition root, not by this function: when
    the app is assembled with a token repository (every Postgres deployment) a
    valid ``Authorization: Bearer stf_…`` header is required. The fully
    in-memory app built by ``create_app()`` for tests and local demos has no
    token store and resolves to the default tenant so the API stays usable
    without setting one up.
    """
    tokens = getattr(request.app.state, "api_tokens", None)
    if not isinstance(tokens, ApiTokenService):
        return DEFAULT_TENANT
    if not getattr(request.app.state, "require_api_token", False):
        return DEFAULT_TENANT

    secret = _bearer_secret(request)
    if secret is None:
        raise _unauthorized("missing bearer token")

    tenant = await tokens.authenticate(secret)
    if tenant is None:
        raise _unauthorized("invalid or revoked bearer token")
    return tenant


def _bearer_secret(request: Request) -> str | None:
    header = request.headers.get("authorization")
    if header is None:
        return None
    scheme, _, value = header.partition(" ")
    if scheme.lower() != "bearer" or not value:
        return None
    return value.strip()


def _unauthorized(detail: str) -> HTTPException:
    # Never echo the presented credential back, not even truncated.
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"www-authenticate": "Bearer"},
    )


JobServiceDependency = Annotated[JobServicePort, Depends(get_job_service)]
JobEventsDependency = Annotated[JobEventBroker | None, Depends(get_job_events)]
ScheduleServiceDependency = Annotated[
    ScheduleServicePort, Depends(get_schedule_service)
]
TenantDependency = Annotated[TenantId, Depends(current_tenant)]
