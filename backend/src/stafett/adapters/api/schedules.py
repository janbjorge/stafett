"""HTTP input adapter for cron → HTTP schedules."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Path, status

from stafett.adapters.api.deps import (
    ScheduleServiceDependency,
    TenantDependency,
    bearer_scheme,
)
from stafett.adapters.api.schemas import CreateScheduleRequest, ScheduleResponse
from stafett.domain.jobs.errors import UnsafeCallbackUrlError
from stafett.domain.schedules.errors import (
    InvalidCronExpressionError,
    ScheduleNotFoundError,
)
from stafett.domain.schedules.models import CreateSchedule, ScheduleId

router = APIRouter(tags=["schedules"], dependencies=[Depends(bearer_scheme)])

_UNAUTHORIZED_RESPONSE = {
    "description": "Missing, invalid, or revoked bearer token.",
    "content": {"application/json": {"example": {"detail": "missing bearer token"}}},
}


@router.post(
    "/schedules",
    status_code=201,
    summary="Create a cron schedule",
    response_description="The schedule was stored and will enqueue jobs on fire.",
    responses={
        401: _UNAUTHORIZED_RESPONSE,
        422: {"description": "The request body failed validation."},
    },
)
async def create_schedule(
    body: CreateScheduleRequest,
    service: ScheduleServiceDependency,
    tenant: TenantDependency,
) -> ScheduleResponse:
    """Register a recurring HTTPS delivery.

    Each fire enqueues a normal Stafett job with the same delivery, retry, and
    signing contract as ``POST /enqueue``. Delivery is **at-least-once**.
    """
    try:
        schedule = await service.create(
            tenant,
            CreateSchedule(
                name=body.name,
                cron_expression=body.cron_expression,
                callback_url=str(body.callback_url),
                payload=body.payload,
                headers=body.headers,
                priority=body.priority,
            ),
        )
    except UnsafeCallbackUrlError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=exc.reason,
        ) from exc
    except InvalidCronExpressionError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="invalid cron expression",
        ) from exc
    return ScheduleResponse.from_schedule(schedule)


@router.get(
    "/schedules",
    summary="List schedules",
    responses={401: _UNAUTHORIZED_RESPONSE},
)
async def list_schedules(
    service: ScheduleServiceDependency,
    tenant: TenantDependency,
) -> list[ScheduleResponse]:
    schedules = await service.list(tenant)
    return [ScheduleResponse.from_schedule(schedule) for schedule in schedules]


@router.get(
    "/schedules/{schedule_id}",
    summary="Fetch a schedule",
    responses={
        401: _UNAUTHORIZED_RESPONSE,
        404: {"description": "No schedule with this id for the calling tenant."},
    },
)
async def get_schedule(
    service: ScheduleServiceDependency,
    tenant: TenantDependency,
    schedule_id: ScheduleId = Path(description="The schedule id."),
) -> ScheduleResponse:
    try:
        schedule = await service.get(tenant, schedule_id)
    except ScheduleNotFoundError as exc:
        raise HTTPException(status_code=404, detail="schedule not found") from exc
    return ScheduleResponse.from_schedule(schedule)


@router.delete(
    "/schedules/{schedule_id}",
    status_code=204,
    summary="Delete a schedule",
    responses={
        401: _UNAUTHORIZED_RESPONSE,
        404: {"description": "No schedule with this id for the calling tenant."},
    },
)
async def delete_schedule(
    service: ScheduleServiceDependency,
    tenant: TenantDependency,
    schedule_id: ScheduleId = Path(description="The schedule id."),
) -> None:
    try:
        await service.delete(tenant, schedule_id)
    except ScheduleNotFoundError as exc:
        raise HTTPException(status_code=404, detail="schedule not found") from exc
