"""Server-rendered control plane and docs shell.

Pages are Jinja2 templates driven by htmx: navigation is boosted, tables refresh
themselves from fragment endpoints, and live job transitions arrive over SSE.
There is no client-side state beyond form inputs and checkbox selection.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import secrets
from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import dataclass
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from markdown_it import MarkdownIt
from sse_starlette.sse import EventSourceResponse

from stafett.adapters.email.messages import login_link_email
from stafett.adapters.web import docs as docs_source
from stafett.adapters.web.deps import (
    ControlPlane,
    LoginServices,
    control_plane,
    login_services,
)
from stafett.adapters.web.security import (
    client_ip,
    csrf_token,
    csrf_valid,
    is_authenticated,
    is_staff,
    log_in,
    log_out,
    no_store,
    operator_name,
    session_tenant,
)
from stafett.adapters.web.templating import asset_url, build_environment
from stafett.config import Settings, get_settings
from stafett.domain.accounts import (
    AccountDeletedError,
    LoginThrottledError,
    SignupClosedError,
)
from stafett.domain.auth import MAX_TOKEN_NAME_LENGTH, ApiTokenId
from stafett.domain.email import (
    EmailDeliveryError,
    InvalidEmailAddressError,
    normalize_email,
)
from stafett.domain.jobs.errors import (
    JobNotFoundError,
    JobNotReplayableError,
    UnsafeUrlError,
)
from stafett.domain.jobs.models import (
    DEFAULT_TENANT_ID,
    JobId,
    JobStatus,
    TenantId,
    utcnow,
)
from stafett.domain.jobs.views import JobState, StatusCounts
from stafett.domain.ratelimit import AttemptScope, TooManyAttemptsError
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

router = APIRouter(include_in_schema=False)
public_router = APIRouter(include_in_schema=False)

# Built once per process. Templates compile on first use and are cached in
# memory; the bytecode cache means a fresh worker does not recompile.
_environment = build_environment()

_markdown = MarkdownIt("commonmark", {"html": False, "linkify": True}).enable("table")

# Notifications arrive per job transition. A burst of deliveries would otherwise
# re-render the metric strip once per job, so the stream coalesces whatever
# lands inside this window into a single push.
COALESCE_SECONDS = 0.2

# What a number input can actually submit, and nothing else. ``int()`` would
# also take "1_0" as 10, "+5", " 5 ", and Arabic-Indic or fullwidth digits --
# none of which any browser sends, so accepting them only commits us to
# keeping them working. Spelled [0-9] because \d matches those digits too.
_DECIMAL_INTEGER = re.compile(r"-?[0-9]+")

# Status order for the ledger's filter chips.
CHIP_ORDER = (
    JobStatus.queued,
    JobStatus.retrying,
    JobStatus.dead,
    JobStatus.delivered,
    JobStatus.canceled,
)

ControlPlaneDependency = Annotated[ControlPlane, Depends(control_plane)]
LoginServicesDependency = Annotated[LoginServices, Depends(login_services)]

_log = logging.getLogger(__name__)


def static(path: str) -> str:
    """Content-addressed static URL, so editing an asset busts its cache."""
    return asset_url(path)


def current_tenant(request: Request) -> TenantId:
    """The tenant this page acts as.

    A customer session carries the tenant its account owns (ADR 0037). The
    operator-password session (ADR 0022) is internal staff access with no
    account behind it, so it keeps looking at the default tenant — which is
    also what the fully in-memory app and its tests run as.

    Read from the signed session and never from a query parameter or header:
    this value is the tenant boundary.
    """
    tenant = session_tenant(request)
    return TenantId(tenant) if tenant is not None else DEFAULT_TENANT_ID


# --------------------------------------------------------------------- helpers


def _require_operator(request: Request) -> None:
    """Guard a control-plane route, bouncing anonymous callers to the login form.

    Raised as an HTTP exception carrying a Location header rather than returned,
    so each route stays a single expression instead of threading an optional
    response through every handler.
    """
    if is_authenticated(request):
        return

    target = request.url.path
    if request.url.query:
        target = f"{target}?{request.url.query}"
    raise HTTPException(
        status_code=status.HTTP_303_SEE_OTHER,
        headers={"location": f"/login?{urlencode({'next': target})}"},
        detail="authentication required",
    )


def _check_csrf(request: Request, submitted: str | None) -> None:
    if not csrf_valid(request, submitted):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="invalid or missing CSRF token",
        )


async def _render(
    request: Request,
    template: str,
    /,
    *,
    with_csrf: bool = True,
    **context: object,
) -> HTMLResponse:
    # Minting a CSRF token writes to the session, so the public landing page
    # opts out and stays cookie-free.
    body = await _environment.get_template(template).render_async(
        static=static,
        csrf=csrf_token(request) if with_csrf else "",
        operator=operator_name(request),
        url_for_events="/events/jobs" if _live_updates_available(request) else None,
        public_site_only=getattr(request.app.state, "public_site_only", False),
        **context,
    )
    return HTMLResponse(body)


def _live_updates_available(request: Request) -> bool:
    """Whether this deployment has a Postgres listener behind the SSE endpoint.

    The in-memory dev app has none, and a shell that advertises `sse-connect`
    anyway leaves the browser reconnecting to a 501 forever. Without it the
    tables fall back to the polling trigger they already carry.
    """
    plane = getattr(request.app.state, "control_plane", None)
    return getattr(plane, "broker", None) is not None


async def _fragment(template: str, /, **context: object) -> HTMLResponse:
    body = await _environment.get_template(template).render_async(
        static=static, **context
    )
    return HTMLResponse(body)


def _page_size(settings: Settings) -> int:
    return settings.dashboard_page_size


def _parse_status(value: str | None) -> JobStatus | None:
    if not value:
        return None
    try:
        return JobStatus(value)
    except ValueError:
        # An unknown chip in a bookmarked URL should show everything rather
        # than error the page.
        return None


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
        return "/app/jobs" + (f"?{urlencode(params)}" if params else "")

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


# ------------------------------------------------------------------- landing


@public_router.get("/")
async def landing(request: Request) -> HTMLResponse:
    return await _render(request, "landing.html", with_csrf=False)


@public_router.get("/about")
async def about(request: Request) -> HTMLResponse:
    return await _render(request, "about.html", with_csrf=False)


@public_router.get("/pricing")
async def pricing(request: Request) -> HTMLResponse:
    return await _render(request, "pricing.html", with_csrf=False)


@public_router.get("/abuse")
async def abuse(request: Request) -> HTMLResponse:
    """Where the delivery User-Agent points (ADR 0034).

    A destination operator reaching this page is not a customer and may be
    having a bad day, so it stays reachable without a session and says what to
    send us and how to stop the traffic themselves.
    """
    return await _render(request, "abuse.html", with_csrf=False)


# --------------------------------------------------------------------- login


@router.get("/login")
async def login_form(
    request: Request,
    next: Annotated[str, Query()] = "/app",
) -> Response:
    if is_authenticated(request):
        return RedirectResponse("/app", status_code=status.HTTP_303_SEE_OTHER)
    return no_store(await _login_page(request, next_url=_safe_next(next)))


async def _login_page(
    request: Request,
    *,
    next_url: str,
    error: str | None = None,
) -> HTMLResponse:
    settings = get_settings()
    return await _render(
        request,
        "login.html",
        next_url=next_url,
        error=error,
        # Which halves of the form to draw. A deployment can have either, both,
        # or — before anything is configured — neither.
        magic_link_enabled=settings.magic_link_login_enabled,
        password_enabled=settings.dashboard_enabled,
        signup_enabled=settings.signup_enabled,
    )


@router.post("/login")
async def login(
    request: Request,
    services: LoginServicesDependency,
    email: Annotated[str, Form()] = "",
    password: Annotated[str, Form()] = "",
    csrf: Annotated[str, Form()] = "",
    next: Annotated[str, Form()] = "/app",
) -> Response:
    """Handle both ways in: an emailed link, or the staff password.

    One endpoint rather than two because the form has one submit button per
    half and the shared failure handling (stale CSRF, re-render with a banner)
    is the bulk of it.
    """
    target = _safe_next(next)

    # A stale token on the *login* form must not dead-end in a 403. The session
    # is empty in exactly the cases that matter — cookie cleared, session
    # expired, or the server restarted with a different signing key — so the form
    # the operator is looking at can never succeed, and a 403 gives them no way
    # out but a manual reload. Re-render with a freshly minted token instead;
    # there is no privileged action to protect until the password checks out.
    if not csrf_valid(request, csrf):
        return no_store(
            await _login_page(
                request,
                next_url=target,
                error="Your session expired. Please try again.",
            )
        )

    if password:
        return await _password_login(request, services, password, target)
    if email:
        return await _request_login_link(request, services, email, target)
    return no_store(
        await _login_page(
            request,
            next_url=target,
            error="Enter your email address to get a login link.",
        )
    )


async def _password_login(
    request: Request, services: LoginServices, password: str, target: str
) -> Response:
    """Internal staff login (ADR 0022), now rate limited (ADR 0042).

    One password protects the whole control plane, so an unlimited guess rate
    is the weakest thing on this surface. Failures are counted per client
    address and a correct password clears the counter, so a locked-out attacker
    cannot lock the operator out with them.
    """
    settings = get_settings()
    subject = _client_subject(request)

    try:
        await services.throttle.guard(AttemptScope.password, subject)
    except TooManyAttemptsError as exc:
        _log.warning("password login locked out", extra={"subject": _masked(subject)})
        return no_store(
            await _login_page(
                request,
                next_url=target,
                error=_too_many_attempts(exc),
            )
        )

    if settings.operator_password is None:
        return no_store(
            await _login_page(
                request,
                next_url=target,
                error=(
                    "The control plane is disabled: set STAFETT_OPERATOR_PASSWORD "
                    "and STAFETT_SESSION_SECRET to enable it."
                ),
            )
        )

    if not secrets.compare_digest(
        password, settings.operator_password.get_secret_value()
    ):
        await services.throttle.record_failure(AttemptScope.password, subject)
        # Deliberately vague, and the attempt is never logged with the input.
        _log.info("password login failed", extra={"subject": _masked(subject)})
        return no_store(
            await _login_page(
                request,
                next_url=target,
                error="Incorrect password.",
            )
        )

    await services.throttle.clear(AttemptScope.password, subject)
    # No tenant on the session: staff access looks at the default tenant, the
    # same one the in-memory app runs as.
    log_in(request, "operator", staff=True)
    _log.info("staff signed in", extra={"subject": _masked(subject)})
    return RedirectResponse(target, status_code=status.HTTP_303_SEE_OTHER)


async def _request_login_link(
    request: Request,
    services: LoginServices,
    raw_email: str,
    target: str,
) -> Response:
    """Mail a single-use link, and say nothing about whether the address is known.

    Every outcome after a valid address renders the same "check your inbox"
    page: throttled, sign-up closed, unknown address. Anything else answers
    "does this address have a Stafett account?" for whoever asks.
    """
    settings = get_settings()
    if not settings.magic_link_login_enabled:
        return no_store(
            await _login_page(
                request,
                next_url=target,
                error=(
                    "Email login is not configured on this deployment. Set "
                    "STAFETT_RESEND_API_KEY, STAFETT_EMAIL_FROM, and "
                    "STAFETT_PUBLIC_BASE_URL."
                ),
            )
        )

    try:
        address = normalize_email(raw_email)
    except InvalidEmailAddressError as exc:
        # Safe to report: it says nothing about who has an account.
        return no_store(await _login_page(request, next_url=target, error=str(exc)))

    # Per address, the domain already refuses one link a minute — that protects
    # a third party from being mailed repeatedly. This is the other half: one
    # client cycling through many addresses (ADR 0042).
    subject = _client_subject(request)
    try:
        await services.throttle.guard(AttemptScope.link_request, subject)
    except TooManyAttemptsError:
        _log.warning(
            "login-link requests locked out", extra={"subject": _masked(subject)}
        )
        # The same page as success, so the limit is not an oracle either.
        return no_store(await _login_sent_page(request, address))

    # Counted before anything is looked up, and whatever the outcome: the cost
    # being limited is the request itself. Counting only the requests that found
    # an account would turn the budget into an enumeration oracle, and counting
    # only the ones that sent mail would leave a broken provider unbounded.
    await services.throttle.record_failure(AttemptScope.link_request, subject)

    try:
        issued = await services.accounts.request_login(address)
    except LoginThrottledError, SignupClosedError, AccountDeletedError:
        return no_store(await _login_sent_page(request, address))

    message = login_link_email(
        to=address,
        url=_login_link(settings, issued.secret, target),
        ttl_minutes=settings.login_link_ttl_minutes,
        is_new_account=issued.is_new_account,
    )
    try:
        await services.email.send(message)
    except EmailDeliveryError:
        # The address is deliberately absent from the log line.
        _log.exception("login link could not be sent")
        return no_store(
            await _login_page(
                request,
                next_url=target,
                error=(
                    "We could not send that email just now. "
                    "Please try again in a moment."
                ),
            )
        )

    return no_store(await _login_sent_page(request, address))


async def _login_sent_page(request: Request, address: str) -> HTMLResponse:
    return await _render(request, "login_sent.html", address=address)


def _login_link(settings: Settings, secret: str, target: str) -> str:
    """Build the absolute URL that carries the login secret.

    The origin comes from configuration, never from the request: a Host header
    is attacker-controlled, and pointing a credential-bearing link at whatever
    host was claimed is how magic links get harvested.
    """
    assert settings.public_base_url is not None, "checked by magic_link_login_enabled"
    query = urlencode({"token": secret, "next": target})
    return f"{settings.public_base_url}/login/verify?{query}"


@router.get("/login/verify")
async def verify_login(
    request: Request,
    services: LoginServicesDependency,
    token: Annotated[str, Query()] = "",
    next: Annotated[str, Query()] = "/app",
) -> Response:
    """Redeem a login link.

    A GET that changes state, which is what a link in an email can be. The
    token is single-use, so a mail scanner that follows links burns it — the
    person then asks for another one, which is the accepted trade for one-click
    login (ADR 0037).
    """
    target = _safe_next(next)
    subject = _client_subject(request)

    try:
        await services.throttle.guard(AttemptScope.link_verify, subject)
    except TooManyAttemptsError:
        _log.warning("link redemption locked out", extra={"subject": _masked(subject)})
        return no_store(
            await _login_page(
                request,
                next_url=target,
                error=(
                    "Too many attempts from this address. "
                    "Wait a few minutes and request a new link."
                ),
            )
        )

    account = await services.accounts.redeem(token)
    if account is None:
        await services.throttle.record_failure(AttemptScope.link_verify, subject)
        return no_store(
            await _login_page(
                request,
                next_url=target,
                error=(
                    "That link has expired or was already used. "
                    "Enter your email to get a new one."
                ),
            )
        )

    await services.throttle.clear(AttemptScope.link_verify, subject)
    log_in(request, str(account.email), tenant_id=str(account.tenant_id))
    _log.info("account signed in", extra={"account": _masked(str(account.email))})
    # Redirect rather than render, so the secret leaves the address bar and
    # never becomes a Referer on a page the account goes on to load.
    return RedirectResponse(target, status_code=status.HTTP_303_SEE_OTHER)


@router.post("/logout")
async def logout(
    request: Request,
    services: LoginServicesDependency,
    csrf: Annotated[str, Form()] = "",
) -> Response:
    """End this session, and every other session the account has open.

    Clearing the cookie only asks *this* browser to forget. A signed cookie
    already copied elsewhere would keep working until it aged out, so logging
    out stamps the account and the freshness middleware refuses anything issued
    before that instant (ADR 0042). A staff password session has no account
    behind it, so there is nothing to stamp.
    """
    _check_csrf(request, csrf)
    tenant = session_tenant(request)
    if tenant is not None:
        await services.accounts.sign_out_everywhere(TenantId(tenant))
    log_out(request)
    return RedirectResponse("/login", status_code=status.HTTP_303_SEE_OTHER)


def _client_subject(request: Request) -> str:
    return client_ip(request, trusted_header=get_settings().client_ip_header)


def _masked(value: str) -> str:
    """A log-safe fragment of an address.

    Authentication events have to be reviewable (OWASP Authentication), and an
    address — email or IP — is personal data that a log is a poor place to
    keep. Enough to correlate two lines, never enough to reconstruct.
    """
    if "@" in value:
        local, _, domain = value.partition("@")
        head = local[0] if local else ""
        return f"{head}***@{domain}"
    head, _, _ = value.rpartition(".")
    return f"{head}.x" if head else "unknown"


def _too_many_attempts(error: TooManyAttemptsError) -> str:
    minutes = max(1, round(error.retry_after_seconds / 60))
    return (
        f"Too many attempts from this address. Try again in about {minutes} "
        f"minute{'s' if minutes != 1 else ''}."
    )


def _safe_next(target: str) -> str:
    """Only allow same-site paths, so ?next= cannot become an open redirect."""
    if not target.startswith("/") or target.startswith("//"):
        return "/app"
    return target


# ------------------------------------------------------------------ overview


@router.get("/app")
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


@router.get("/app/fragment/recent")
async def recent_fragment(
    request: Request,
    plane: ControlPlaneDependency,
) -> Response:
    _require_operator(request)
    settings = get_settings()
    recent = await plane.reads.recent(current_tenant(request))
    return no_store(
        await _fragment(
            "fragments/recent_rows.html",
            recent=recent,
            max_attempts=settings.max_delivery_attempts,
        )
    )


# --------------------------------------------------------------- jobs ledger


@router.get("/app/jobs")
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


def _fragment_url(selected: JobStatus | None, search: str | None, offset: int) -> str:
    query = _ledger_query(selected, search, offset)
    return "/app/jobs/fragment" + (f"?{query}" if query else "")


def _page_url_builder(
    selected: JobStatus | None, search: str | None
) -> Callable[[int], str]:
    def build(offset: int) -> str:
        query = _ledger_query(selected, search, offset)
        return "/app/jobs" + (f"?{query}" if query else "")

    return build


@router.get("/app/jobs/fragment")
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
            "fragments/jobs_rows.html",
            page=page,
            max_attempts=settings.max_delivery_attempts,
            fragment_url=_fragment_url(selected, q, offset),
        )
    )


# ---------------------------------------------------------------- job detail


@router.get("/app/jobs/{job_id}")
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


@router.get("/app/jobs/{job_id}/fragment")
async def job_attempts_fragment(
    request: Request,
    plane: ControlPlaneDependency,
    job_id: JobId,
) -> Response:
    _require_operator(request)
    job = await _load_job(request, plane, job_id)
    attempts = await plane.attempts.list_for_job(job_id)
    return no_store(
        await _fragment("fragments/attempt_rows.html", job=job, attempts=attempts)
    )


async def _load_job(request: Request, plane: ControlPlane, job_id: JobId) -> JobState:
    try:
        return await plane.jobs.get(current_tenant(request), job_id)
    except JobNotFoundError as exc:
        raise HTTPException(status_code=404, detail="job not found") from exc


# ---------------------------------------------------------------------- DLQ


@router.get("/app/dlq")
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


@router.get("/app/dlq/fragment")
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
            "fragments/dlq_rows.html",
            page=page,
            max_attempts=settings.max_delivery_attempts,
        )
    )


@router.post("/app/jobs/{job_id}/replay")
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
    return RedirectResponse(
        f"/app/jobs/{job_id}", status_code=status.HTTP_303_SEE_OTHER
    )


@router.post("/app/dlq/replay")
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
        f"/app/dlq?{urlencode({'replayed': summary})}",
        status_code=status.HTTP_303_SEE_OTHER,
    )


def _replay_summary(replayed: Sequence[JobId], skipped: Sequence[JobId]) -> str:
    if not replayed and not skipped:
        return "Nothing selected."
    parts = [f"Replayed {len(replayed)} job(s)."]
    if skipped:
        parts.append(f"{len(skipped)} skipped: no longer dead-lettered.")
    return " ".join(parts)


# -------------------------------------------------------------------- tokens


@router.get("/app/tokens")
async def tokens_page(
    request: Request,
    plane: ControlPlaneDependency,
) -> Response:
    _require_operator(request)
    return no_store(await _tokens_view(request, plane))


@router.post("/app/tokens")
async def create_token(
    request: Request,
    plane: ControlPlaneDependency,
    name: Annotated[str, Form()] = "",
    csrf: Annotated[str, Form()] = "",
) -> Response:
    _require_operator(request)
    _check_csrf(request, csrf)

    try:
        created = await plane.tokens.create(current_tenant(request), name)
    except ValueError as exc:
        return no_store(await _tokens_view(request, plane, error=str(exc)))

    # Rendered rather than redirected on purpose: the secret exists only in this
    # response. A redirect would drop it, and it cannot be fetched again.
    return no_store(await _tokens_view(request, plane, created_secret=created.secret))


@router.post("/app/tokens/{token_id}/revoke")
async def revoke_token(
    request: Request,
    plane: ControlPlaneDependency,
    token_id: ApiTokenId,
    csrf: Annotated[str, Form()] = "",
) -> Response:
    _require_operator(request)
    _check_csrf(request, csrf)
    await plane.tokens.revoke(current_tenant(request), token_id)
    return RedirectResponse("/app/tokens", status_code=status.HTTP_303_SEE_OTHER)


async def _tokens_view(
    request: Request,
    plane: ControlPlane,
    *,
    created_secret: str | None = None,
    error: str | None = None,
) -> HTMLResponse:
    tenant = current_tenant(request)
    tokens, metrics = await asyncio.gather(
        plane.tokens.list_active(tenant),
        plane.reads.metrics(tenant),
    )
    return await _render(
        request,
        "tokens.html",
        active="tokens",
        page_title="API tokens",
        tokens=tokens,
        created_secret=created_secret,
        error=error,
        dead_count=metrics.dead,
        max_name_length=MAX_TOKEN_NAME_LENGTH,
    )


# ------------------------------------------------------------------- profile


@router.get("/app/profile")
async def profile_page(
    request: Request,
    plane: ControlPlaneDependency,
) -> Response:
    """Account, payment (to be announced), and this month's metered usage.

    The usage half is read-only. There is no provider integration yet, so
    nothing here starts a checkout or changes a plan; it reports the meter the
    enqueue gate acts on (ADR 0039).
    """
    _require_operator(request)
    return no_store(await _profile_view(request, plane))


@router.post("/app/profile/delete")
async def delete_account(
    request: Request,
    plane: ControlPlaneDependency,
    confirm_email: Annotated[str, Form()] = "",
    csrf: Annotated[str, Form()] = "",
) -> Response:
    """Light delete (see ``AccountService.delete_account``): no purge.

    Revokes every API token and signs the account out everywhere, then blocks
    its email from logging in or signing up again for 30 days before the row
    is dropped for good. The tenant's jobs, schedules, and billing history are
    untouched — deleting them outright is not built yet (notes/gdpr.md), and
    keeping the tenant alive is also what stops a delete-then-recreate loop
    from resetting the free plan's monthly allowance.
    """
    _require_operator(request)
    _check_csrf(request, csrf)

    if is_staff(request):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="the operator-password session has no account to delete",
        )

    tenant = current_tenant(request)
    expected = operator_name(request)
    if confirm_email.strip().lower() != expected.lower():
        return no_store(
            await _profile_view(
                request,
                plane,
                delete_error=(
                    "That did not match your account email. Nothing was deleted."
                ),
            )
        )

    await plane.tokens.revoke_all(tenant)
    await plane.accounts.delete_account(tenant)
    log_out(request)
    return RedirectResponse("/login", status_code=status.HTTP_303_SEE_OTHER)


async def _profile_view(
    request: Request,
    plane: ControlPlane,
    *,
    delete_error: str | None = None,
) -> HTMLResponse:
    tenant = current_tenant(request)
    snapshot, metrics = await asyncio.gather(
        plane.billing.snapshot(tenant),
        plane.reads.metrics(tenant),
    )
    return await _render(
        request,
        "profile.html",
        active="profile",
        page_title="Profile",
        billing=snapshot,
        tenant=tenant,
        dead_count=metrics.dead,
        is_staff=is_staff(request),
        delete_error=delete_error,
    )


# ----------------------------------------------------------------- schedules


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
    follow-up request. The jobs and DLQ tables cannot be pushed that way — the
    server does not know each client's filter or page — so they get a bare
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


# ---------------------------------------------------------------------- docs


@public_router.get("/docs")
async def docs_index(request: Request) -> Response:
    pages = docs_source.available()
    if not pages:
        raise HTTPException(status_code=404, detail="documentation is not bundled")
    return await _docs_page(request, pages[0].slug)


@public_router.get("/docs/{slug}")
async def docs_page(request: Request, slug: str) -> Response:
    return await _docs_page(request, slug)


@router.get("/api-docs")
async def api_docs(request: Request) -> HTMLResponse:
    """Serve the OpenAPI explorer with vendored assets.

    Registered here rather than left to FastAPI so the page can reference the
    Swagger bundle on our own origin and keep its boot call out of the markup.
    """
    return await _render(request, "api_docs.html", with_csrf=False)


async def _docs_page(request: Request, slug: str) -> Response:
    pages = docs_source.available()
    page = next((item for item in pages if item.slug == slug), None)
    if page is None:
        raise HTTPException(status_code=404, detail="documentation page not found")

    content = _markdown.render(docs_source.read(page))
    return await _render(
        request,
        "docs.html",
        page_title=page.title,
        content=content,
    )
