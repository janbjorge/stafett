"""API tokens and the read-only billing snapshot."""

from __future__ import annotations

import asyncio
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


# ------------------------------------------------------------------- billing


@router.get("/app/billing")
async def billing_page(
    request: Request,
    plane: ControlPlaneDependency,
) -> Response:
    """This month's metered usage and what it has accrued (ADR 0039).

    Read-only. There is no provider integration yet, so nothing here starts a
    checkout or changes a plan; it reports the meter the enqueue gate acts on.
    """
    _require_operator(request)
    tenant = current_tenant(request)
    snapshot, metrics = await asyncio.gather(
        plane.billing.snapshot(tenant),
        plane.reads.metrics(tenant),
    )
    return no_store(
        await _render(
            request,
            "billing.html",
            active="billing",
            page_title="Billing",
            billing=snapshot,
            tenant=tenant,
            dead_count=metrics.dead,
        )
    )
