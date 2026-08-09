"""API tokens and the read-only billing snapshot."""

from __future__ import annotations

import asyncio
from typing import Annotated

from fastapi import Form, HTTPException, Request, status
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
from stafett.adapters.web.session import is_staff, log_out, operator_name
from stafett.config import get_settings
from stafett.domain.auth import MAX_TOKEN_NAME_LENGTH, ApiTokenId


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
        dev_impersonate_enabled=get_settings().email_log_links,
    )
