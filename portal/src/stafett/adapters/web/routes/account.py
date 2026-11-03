"""The signed-in home: the quickstart and the account."""

from __future__ import annotations

from typing import Annotated

from fastapi import Form, HTTPException, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from stafett.adapters.web.middleware import no_store
from stafett.adapters.web.routes._shared import (
    ControlPlaneDependency,
    _check_csrf,
    _render,
    _require_operator,
    current_customer,
    router,
)
from stafett.adapters.web.session import is_staff, log_out, operator_name
from stafett.config import get_settings

# The images the quickstart runs, one per role. E6 publishes them; until
# then the commands show the shape of an install rather than something that
# pulls today.
ENQUEUE_IMAGE = "ghcr.io/janbjorge/stafett-enqueue:edge"
DELIVER_IMAGE = "ghcr.io/janbjorge/stafett-deliver:edge"


# Login lands on "/" by default, so the profile answers there too while it is
# the only page behind the login.
@router.get("/")
@router.get("/profile")
async def profile_page(request: Request) -> Response:
    _require_operator(request)
    return no_store(await _profile_view(request))


@router.post("/profile/delete")
async def delete_account(
    request: Request,
    plane: ControlPlaneDependency,
    confirm_email: Annotated[str, Form()] = "",
    csrf: Annotated[str, Form()] = "",
) -> Response:
    """Light delete (see ``AccountService.delete_account``): no purge.

    Signs the account out everywhere, then blocks its email from logging in or
    signing up again for 30 days before the row is dropped for good.
    """
    _require_operator(request)
    _check_csrf(request, csrf)

    if is_staff(request):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="the operator-password session has no account to delete",
        )

    expected = operator_name(request)
    if confirm_email.strip().lower() != expected.lower():
        return no_store(
            await _profile_view(
                request,
                delete_error=(
                    "That did not match your account email. Nothing was deleted."
                ),
            )
        )

    await plane.accounts.delete_account(current_customer(request))
    log_out(request)
    return RedirectResponse("/login", status_code=status.HTTP_303_SEE_OTHER)


async def _profile_view(
    request: Request,
    *,
    delete_error: str | None = None,
) -> HTMLResponse:
    return await _render(
        request,
        "profile.html",
        active="profile",
        page_title="Profile",
        is_staff=is_staff(request),
        delete_error=delete_error,
        enqueue_image=ENQUEUE_IMAGE,
        deliver_image=DELIVER_IMAGE,
        dev_impersonate_enabled=get_settings().email_log_links,
    )
