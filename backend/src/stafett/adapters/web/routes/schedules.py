"""Recurring-fire schedule CRUD."""

from __future__ import annotations

import asyncio
import re
from typing import Annotated

from fastapi import Form, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from stafett.adapters.web.deps import ControlPlane
from stafett.adapters.web.middleware import no_store
from stafett.adapters.web.routes._shared import (
    ControlPlaneDependency,
    _check_csrf,
    _render,
    _require_operator,
    current_tenant,
    router,
)
from stafett.domain.jobs.errors import UnsafeUrlError
from stafett.domain.schedules.errors import (
    InvalidCronExpressionError,
    ScheduleNotFoundError,
)
from stafett.domain.schedules.models import (
    MAX_CRON_EXPRESSION_LENGTH,
    MAX_SCHEDULE_NAME_LENGTH,
    CreateSchedule,
    ScheduleId,
)

# What a number input can actually submit, and nothing else. ``int()`` would
# also take "1_0" as 10, "+5", " 5 ", and Arabic-Indic or fullwidth digits --
# none of which any browser sends, so accepting them only commits us to
# keeping them working. Spelled [0-9] because \d matches those digits too.
_DECIMAL_INTEGER = re.compile(r"-?[0-9]+")


@router.get("/app/schedules")
async def schedules_page(
    request: Request,
    plane: ControlPlaneDependency,
) -> Response:
    _require_operator(request)
    return no_store(await _schedules_view(request, plane))


@router.post("/app/schedules")
async def create_schedule(
    request: Request,
    plane: ControlPlaneDependency,
    name: Annotated[str, Form()] = "",
    cron_expression: Annotated[str, Form()] = "",
    url: Annotated[str, Form()] = "",
    # Taken as text and parsed against _DECIMAL_INTEGER below, deliberately.
    # Typed as ``int`` this would be a RequestValidationError, and nothing
    # handles those, so a typo would replace the page with FastAPI's 422 JSON
    # body. Every other way this form can fail re-renders the page with an
    # inline banner, and a bad number should not be the one exception. The
    # range is not checked here: the domain owns MIN_PRIORITY..MAX_PRIORITY and
    # reports it the same way.
    priority: Annotated[str, Form()] = "0",
    csrf: Annotated[str, Form()] = "",
) -> Response:
    _require_operator(request)
    _check_csrf(request, csrf)

    # The field is optional, so a cleared input means the default rather than a
    # number the operator got wrong. Exactly empty, not "blank-ish": whitespace
    # is not something the input can produce.
    if priority == "":
        priority_value = 0
    elif _DECIMAL_INTEGER.fullmatch(priority):
        priority_value = int(priority)
    else:
        return no_store(
            await _schedules_view(request, plane, error="priority must be an integer")
        )

    if not url.startswith("https://"):
        return no_store(
            await _schedules_view(request, plane, error="URL must be https://")
        )

    try:
        await plane.schedules.create(
            current_tenant(request),
            CreateSchedule(
                name=name,
                cron_expression=cron_expression,
                url=url,
                priority=priority_value,
            ),
        )
    except InvalidCronExpressionError:
        return no_store(
            await _schedules_view(request, plane, error="invalid cron expression")
        )
    except UnsafeUrlError as exc:
        return no_store(await _schedules_view(request, plane, error=exc.reason))
    except ValueError as exc:
        return no_store(await _schedules_view(request, plane, error=str(exc)))

    return RedirectResponse("/app/schedules", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/app/schedules/{schedule_id}/delete")
async def delete_schedule(
    request: Request,
    plane: ControlPlaneDependency,
    schedule_id: ScheduleId,
    csrf: Annotated[str, Form()] = "",
) -> Response:
    _require_operator(request)
    _check_csrf(request, csrf)
    try:
        await plane.schedules.delete(current_tenant(request), schedule_id)
    except ScheduleNotFoundError:
        pass
    return RedirectResponse("/app/schedules", status_code=status.HTTP_303_SEE_OTHER)


async def _schedules_view(
    request: Request,
    plane: ControlPlane,
    *,
    error: str | None = None,
) -> HTMLResponse:
    tenant = current_tenant(request)
    schedule_rows, metrics = await asyncio.gather(
        plane.schedules.list(tenant),
        plane.reads.metrics(tenant),
    )
    return await _render(
        request,
        "schedules.html",
        active="schedules",
        page_title="Schedules",
        schedules=schedule_rows,
        error=error,
        dead_count=metrics.dead,
        max_name_length=MAX_SCHEDULE_NAME_LENGTH,
        max_cron_length=MAX_CRON_EXPRESSION_LENGTH,
    )
