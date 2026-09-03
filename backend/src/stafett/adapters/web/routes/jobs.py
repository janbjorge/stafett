"""Jobs ledger, job detail, dead-letter queue, and the live SSE shell."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import dataclass
from typing import Annotated
from urllib.parse import urlencode

from fastapi import Form, HTTPException, Query, Request, status
from fastapi.responses import RedirectResponse, Response
from sse_starlette.sse import EventSourceResponse

from stafett.adapters.web.deps import ControlPlane
from stafett.adapters.web.middleware import no_store
from stafett.adapters.web.routes._shared import (
    ControlPlaneDependency,
    _check_csrf,
    _environment,
    _fragment,
    _page_size,
    _render,
    _require_operator,
    current_tenant,
    router,
)
from stafett.config import get_settings
from stafett.domain.jobs.errors import JobNotFoundError, JobNotReplayableError
from stafett.domain.jobs.models import JobId, JobStatus, TenantId, utcnow
from stafett.domain.jobs.views import JobState, StatusCounts

# Status order for the ledger's filter chips.
CHIP_ORDER = (
    JobStatus.queued,
    JobStatus.retrying,
    JobStatus.dead,
    JobStatus.delivered,
    JobStatus.canceled,
)

# Notifications arrive per job transition. A burst of deliveries would otherwise
# re-render the metric strip once per job, so the stream coalesces whatever
# lands inside this window into a single push.
COALESCE_SECONDS = 0.2


@dataclass(frozen=True, slots=True)
class Chip:
    label: str
    count: int
    href: str
    active: bool
    value: str | None


def _chips(
    counts: StatusCounts, selected: JobStatus | None, search: str | None
) -> list[Chip]:
    def href(status: JobStatus | None) -> str:
        params: dict[str, str] = {}
        if status is not None:
            params["status"] = status.value
        if search:
            params["q"] = search
        return "/jobs" + (f"?{urlencode(params)}" if params else "")

    chips = [
        Chip(
            label="ALL",
            count=counts.total,
            href=href(None),
            active=selected is None,
            value=None,
        )
    ]
    chips.extend(
        Chip(
            label=status.value.upper(),
            count=counts.of(status),
            href=href(status),
            active=selected is status,
            value=status.value,
        )
        for status in CHIP_ORDER
    )
    return chips


def _ledger_query(
    status_value: JobStatus | None, search: str | None, offset: int
) -> str:
    params: dict[str, str] = {}
    if status_value is not None:
        params["status"] = status_value.value
    if search:
        params["q"] = search
    if offset:
        params["offset"] = str(offset)
    return urlencode(params)


def _parse_status(value: str | None) -> JobStatus | None:
    if not value:
        return None
    try:
        return JobStatus(value)
    except ValueError:
        # An unknown chip in a bookmarked URL should show everything rather
        # than error the page.
        return None


def _fragment_url(selected: JobStatus | None, search: str | None, offset: int) -> str:
    query = _ledger_query(selected, search, offset)
    return "/jobs/fragment" + (f"?{query}" if query else "")


def _page_url_builder(
    selected: JobStatus | None, search: str | None
) -> Callable[[int], str]:
    def build(offset: int) -> str:
        query = _ledger_query(selected, search, offset)
        return "/jobs" + (f"?{query}" if query else "")

    return build


# ------------------------------------------------------------------ overview


@router.get("/")
async def overview(
    request: Request,
    plane: ControlPlaneDependency,
) -> Response:
    _require_operator(request)
    tenant = current_tenant(request)
    settings = get_settings()

    metrics, throughput, endpoints, recent = await asyncio.gather(
        plane.reads.metrics(tenant),
        plane.reads.throughput(tenant),
        plane.reads.endpoint_health(tenant),
        plane.reads.recent(tenant),
    )
    return no_store(
        await _render(
            request,
            "overview.html",
            active="overview",
            page_title="Overview",
            metrics=metrics,
            throughput=throughput,
            endpoints=endpoints,
            recent=recent,
            dead_count=metrics.dead,
            since=utcnow(),
            max_attempts=settings.max_delivery_attempts,
        )
    )


@router.get("/fragment/recent")
async def recent_fragment(
    request: Request,
    plane: ControlPlaneDependency,
) -> Response:
    _require_operator(request)
    settings = get_settings()
    recent = await plane.reads.recent(current_tenant(request))
    return no_store(
        await _fragment(
            request,
            "fragments/recent_rows.html",
            recent=recent,
            max_attempts=settings.max_delivery_attempts,
        )
    )


# --------------------------------------------------------------- jobs ledger


@router.get("/jobs")
async def jobs(
    request: Request,
    plane: ControlPlaneDependency,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    q: Annotated[str | None, Query()] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Response:
    _require_operator(request)
    tenant = current_tenant(request)
    settings = get_settings()
    selected = _parse_status(status_filter)
    limit = _page_size(settings)

    page, counts = await asyncio.gather(
        plane.reads.page(tenant, status=selected, search=q, limit=limit, offset=offset),
        plane.reads.status_counts(tenant),
    )
    return no_store(
        await _render(
            request,
            "jobs.html",
            active="jobs",
            page_title="Jobs",
            page=page,
            chips=_chips(counts, selected, q),
            status=selected.value if selected else None,
            search=q,
            dead_count=counts.of(JobStatus.dead),
            max_attempts=settings.max_delivery_attempts,
            fragment_url=_fragment_url(selected, q, offset),
            page_url=_page_url_builder(selected, q),
        )
    )


@router.get("/jobs/fragment")
async def jobs_fragment(
    request: Request,
    plane: ControlPlaneDependency,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    q: Annotated[str | None, Query()] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Response:
    _require_operator(request)
    settings = get_settings()
    selected = _parse_status(status_filter)
    page = await plane.reads.page(
        current_tenant(request),
        status=selected,
        search=q,
        limit=_page_size(settings),
        offset=offset,
    )
    return no_store(
        await _fragment(
            request,
            "fragments/jobs_rows.html",
            page=page,
            max_attempts=settings.max_delivery_attempts,
            fragment_url=_fragment_url(selected, q, offset),
        )
    )


# ---------------------------------------------------------------- job detail


@router.get("/jobs/{job_id}")
async def job_detail(
    request: Request,
    plane: ControlPlaneDependency,
    job_id: JobId,
) -> Response:
    _require_operator(request)
    settings = get_settings()
    job = await _load_job(request, plane, job_id)
    attempts = await plane.attempts.list_for_job(job_id)
    return no_store(
        await _render(
            request,
            "job_detail.html",
            active="jobs",
            page_title=f"Job {job_id}",
            job=job,
            attempts=attempts,
            dead_count=(await plane.reads.metrics(current_tenant(request))).dead,
            max_attempts=settings.max_delivery_attempts,
        )
    )


@router.get("/jobs/{job_id}/fragment")
async def job_attempts_fragment(
    request: Request,
    plane: ControlPlaneDependency,
    job_id: JobId,
) -> Response:
    _require_operator(request)
    job = await _load_job(request, plane, job_id)
    attempts = await plane.attempts.list_for_job(job_id)
    return no_store(
        await _fragment(
            request, "fragments/attempt_rows.html", job=job, attempts=attempts
        )
    )


async def _load_job(request: Request, plane: ControlPlane, job_id: JobId) -> JobState:
    try:
        return await plane.jobs.get(current_tenant(request), job_id)
    except JobNotFoundError as exc:
        raise HTTPException(status_code=404, detail="job not found") from exc


# ---------------------------------------------------------------------- DLQ


@router.get("/dlq")
async def dead_letter_queue(
    request: Request,
    plane: ControlPlaneDependency,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Response:
    _require_operator(request)
    settings = get_settings()
    page = await plane.reads.dead_letter(
        current_tenant(request), limit=_page_size(settings), offset=offset
    )
    return no_store(
        await _render(
            request,
            "dlq.html",
            active="dlq",
            page_title="Dead-letter queue",
            page=page,
            dead_count=page.total,
            max_attempts=settings.max_delivery_attempts,
            flash=request.query_params.get("replayed"),
        )
    )


@router.get("/dlq/fragment")
async def dead_letter_fragment(
    request: Request,
    plane: ControlPlaneDependency,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Response:
    _require_operator(request)
    settings = get_settings()
    page = await plane.reads.dead_letter(
        current_tenant(request), limit=_page_size(settings), offset=offset
    )
    return no_store(
        await _fragment(
            request,
            "fragments/dlq_rows.html",
            page=page,
            max_attempts=settings.max_delivery_attempts,
        )
    )


@router.post("/jobs/{job_id}/replay")
async def replay_job(
    request: Request,
    plane: ControlPlaneDependency,
    job_id: JobId,
    csrf: Annotated[str, Form()] = "",
) -> Response:
    _require_operator(request)
    _check_csrf(request, csrf)
    try:
        await plane.replay.replay(current_tenant(request), job_id)
    except JobNotFoundError as exc:
        raise HTTPException(status_code=404, detail="job not found") from exc
    except JobNotReplayableError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="job is not in the dead-letter queue",
        ) from exc
    return RedirectResponse(f"/jobs/{job_id}", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/dlq/replay")
async def replay_selected(
    request: Request,
    plane: ControlPlaneDependency,
    csrf: Annotated[str, Form()] = "",
    job_id: Annotated[list[JobId] | None, Form()] = None,
) -> Response:
    _require_operator(request)
    _check_csrf(request, csrf)

    report = await plane.replay.replay_many(current_tenant(request), job_id or [])
    summary = _replay_summary(report.replayed, report.skipped)
    return RedirectResponse(
        f"/dlq?{urlencode({'replayed': summary})}",
        status_code=status.HTTP_303_SEE_OTHER,
    )


def _replay_summary(replayed: Sequence[JobId], skipped: Sequence[JobId]) -> str:
    if not replayed and not skipped:
        return "Nothing selected."
    parts = [f"Replayed {len(replayed)} job(s)."]
    if skipped:
        parts.append(f"{len(skipped)} skipped: no longer dead-lettered.")
    return " ".join(parts)


# ----------------------------------------------------------------------- SSE


@router.get("/events/jobs")
async def job_events(
    request: Request,
    plane: ControlPlaneDependency,
) -> Response:
    _require_operator(request)
    if plane.broker is None:
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail="live updates require a Postgres listener connection",
        )
    return EventSourceResponse(job_event_stream(request, plane))


async def job_event_stream(
    request: Request, plane: ControlPlane
) -> AsyncIterator[dict[str, str]]:
    """Push shell updates, and nudge filter-dependent tables to refetch.

    Filter-independent regions ship as rendered HTML so the browser needs no
    follow-up request. The jobs and DLQ tables cannot be pushed that way: the
    server does not know each client's filter or page, so they get a bare
    signal and refetch themselves.
    """
    assert plane.broker is not None
    tenant = current_tenant(request)

    async with plane.broker.subscribe() as queue:
        for message in await _shell_events(plane, tenant):
            yield message

        while True:
            if await request.is_disconnected():
                return

            event = await queue.get()
            if event.tenant_id != tenant:
                continue

            # Coalesce a burst: a hundred deliveries should cost one re-render.
            await asyncio.sleep(COALESCE_SECONDS)
            while not queue.empty():
                with contextlib.suppress(asyncio.QueueEmpty):
                    queue.get_nowait()

            for message in await _shell_events(plane, tenant):
                yield message
            yield {"event": "jobs-changed", "data": "1"}


async def _shell_events(plane: ControlPlane, tenant: TenantId) -> list[dict[str, str]]:
    metrics = await plane.reads.metrics(tenant)
    metrics_html, badge_html, freshness_html = await asyncio.gather(
        _environment.get_template("fragments/metrics.html").render_async(
            metrics=metrics
        ),
        _environment.get_template("fragments/dlq_badge.html").render_async(
            dead_count=metrics.dead
        ),
        _environment.get_template("fragments/freshness.html").render_async(
            since=utcnow()
        ),
    )
    return [
        {"event": "metrics", "data": _one_line(metrics_html)},
        {"event": "dlq-badge", "data": _one_line(badge_html)},
        {"event": "freshness", "data": _one_line(freshness_html)},
    ]


def _one_line(markup: str) -> str:
    """Collapse rendered HTML to a single line.

    SSE frames are newline-delimited. sse-starlette would split a multi-line
    payload into several ``data:`` lines, which the browser rejoins with "\\n";
    collapsing here keeps the swapped markup byte-identical to a normal render.
    """
    return " ".join(line.strip() for line in markup.splitlines() if line.strip())
