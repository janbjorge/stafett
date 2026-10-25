"""Router objects, template rendering, and guards shared by every route module."""

from __future__ import annotations

from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import HTMLResponse, PlainTextResponse

from stafett.adapters.web.csrf import csrf_token, csrf_valid
from stafett.adapters.web.deps import (
    ControlPlane,
    LoginServices,
    control_plane,
    login_services,
)
from stafett.adapters.web.session import (
    is_authenticated,
    is_staff,
    operator_name,
    session_customer,
)
from stafett.adapters.web.templating import asset_url, build_environment
from stafett.domain.customers import DEFAULT_CUSTOMER_ID, CustomerId

# Control plane, served at the root of its own origin (ADR 0008).
router = APIRouter(include_in_schema=False)
# Public marketing site and prose docs.
public_router = APIRouter(include_in_schema=False)


def robots(*, allow: bool) -> PlainTextResponse:
    """A crawl policy for one whole origin.

    Each origin serves its own, because a robots file governs only the host that
    served it (ADR 0008): the site's permissive policy says nothing about the
    control plane, and the control plane's refusal says nothing about the site.
    """
    rule = "Allow: /" if allow else "Disallow: /"
    return PlainTextResponse(f"User-agent: *\n{rule}\n")


# Built once per process. Templates compile on first use and are cached in
# memory; the bytecode cache means a fresh worker does not recompile.
_environment = build_environment()

ControlPlaneDependency = Annotated[ControlPlane, Depends(control_plane)]
LoginServicesDependency = Annotated[LoginServices, Depends(login_services)]


def static(path: str) -> str:
    """Content-addressed static URL, so editing an asset busts its cache."""
    return asset_url(path)


def current_customer(request: Request) -> CustomerId:
    """The customer this page acts as.

    A customer session carries the customer its account owns (ADR 0008). The
    operator-password session (ADR 0008) is internal staff access with no
    account behind it, so it keeps looking at the default customer, which is
    also what the fully in-memory app and its tests run as.

    Read from the signed session and never from a query parameter or header:
    this value is the customer boundary.
    """
    customer = session_customer(request)
    return CustomerId(customer) if customer is not None else DEFAULT_CUSTOMER_ID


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


def _require_staff(request: Request) -> None:
    """A customer session is authenticated too; only the operator login is staff."""
    _require_operator(request)
    if not is_staff(request):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="staff only")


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
        staff=is_staff(request),
        **context,
    )
    return HTMLResponse(body)


async def _render_text(template: str, /, **context: object) -> PlainTextResponse:
    """Render a plain-text artefact from the same template directory.

    Takes no request: these files are the same bytes for every caller, so there
    is no session to read and no CSRF token to mint.
    """
    body = await _environment.get_template(template).render_async(**context)
    return PlainTextResponse(body)
