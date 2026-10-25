"""Login, magic-link verification, and logout."""

from __future__ import annotations

import logging
import secrets
from typing import Annotated
from urllib.parse import urlencode

from fastapi import Form, HTTPException, Query, Request, status
from fastapi.responses import (
    HTMLResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
)

from stafett.adapters.email.messages import login_link_email
from stafett.adapters.web.csrf import csrf_valid
from stafett.adapters.web.deps import LoginServices
from stafett.adapters.web.middleware import no_store
from stafett.adapters.web.routes._shared import (
    LoginServicesDependency,
    _check_csrf,
    _render,
    _require_operator,
    robots,
    router,
)
from stafett.adapters.web.session import (
    client_ip,
    is_authenticated,
    is_staff,
    log_in,
    log_out,
    session_customer,
)
from stafett.config import Settings, get_settings
from stafett.domain.accounts import (
    AccountDeletedError,
    LoginThrottledError,
    SignupClosedError,
)
from stafett.domain.customers import CustomerId
from stafett.domain.email import (
    EmailDeliveryError,
    InvalidEmailAddressError,
    normalize_email,
)
from stafett.domain.ratelimit import AttemptScope, TooManyAttemptsError

_log = logging.getLogger(__name__)


@router.get("/robots.txt")
async def robots_txt() -> PlainTextResponse:
    """Keep the control plane out of search results.

    Every page here bounces an anonymous caller to ``/login``, so a crawler that
    indexed the origin would publish nothing but the login form under a pile of
    dashboard URLs. Lives with login because it is the other route here that
    exists for callers who have no session.
    """
    return robots(allow=False)


@router.get("/login")
async def login_form(
    request: Request,
    next: Annotated[str, Query()] = "/",
) -> Response:
    if is_authenticated(request):
        return RedirectResponse("/", status_code=status.HTTP_303_SEE_OTHER)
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
        # or (before anything is configured) neither.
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
    next: Annotated[str, Form()] = "/",
) -> Response:
    """Handle both ways in: an emailed link, or the staff password.

    One endpoint rather than two because the form has one submit button per
    half and the shared failure handling (stale CSRF, re-render with a banner)
    is the bulk of it.
    """
    target = _safe_next(next)

    # A stale token on the *login* form must not dead-end in a 403. The session
    # is empty in exactly the cases that matter (cookie cleared, session
    # expired, or the server restarted with a different signing key), so the form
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
    """Internal staff login (ADR 0008), now rate limited (ADR 0008).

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
    # No customer on the session: staff access looks at the default customer, the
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
                    "STAFETT_APP_BASE_URL."
                ),
            )
        )

    try:
        address = normalize_email(raw_email)
    except InvalidEmailAddressError as exc:
        # Safe to report: it says nothing about who has an account.
        return no_store(await _login_page(request, next_url=target, error=str(exc)))

    # Per address, the domain already refuses one link a minute: that protects
    # a third party from being mailed repeatedly. This is the other half: one
    # client cycling through many addresses (ADR 0008).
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
    assert settings.app_base_url is not None, "checked by magic_link_login_enabled"
    query = urlencode({"token": secret, "next": target})
    return f"{settings.app_base_url}/login/verify?{query}"


@router.get("/login/verify")
async def verify_login(
    request: Request,
    services: LoginServicesDependency,
    token: Annotated[str, Query()] = "",
    next: Annotated[str, Query()] = "/",
) -> Response:
    """Redeem a login link.

    A GET that changes state, which is what a link in an email can be. The
    token is single-use, so a mail scanner that follows links burns it. The
    person then asks for another one, which is the accepted trade for one-click
    login (ADR 0008).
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
    log_in(request, str(account.email), customer_id=str(account.customer_id))
    _log.info("account signed in", extra={"account": _masked(str(account.email))})
    # Redirect rather than render, so the secret leaves the address bar and
    # never becomes a Referer on a page the account goes on to load.
    return RedirectResponse(target, status_code=status.HTTP_303_SEE_OTHER)


@router.post("/impersonate")
async def impersonate(
    request: Request,
    services: LoginServicesDependency,
    email: Annotated[str, Form()] = "",
    csrf: Annotated[str, Form()] = "",
) -> Response:
    """Staff-only dev shortcut: become a customer account with no email hop.

    Only reachable from an already-authenticated operator-password session,
    and only while ``STAFETT_EMAIL_LOG_LINKS`` is set: the same flag that
    marks this deployment as having no real email provider (ADR 0008). Turning
    that flag off turns this off too, on purpose: it has no place once real
    customers exist.
    """
    _require_operator(request)
    _check_csrf(request, csrf)

    if not is_staff(request):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="already signed in as a customer account",
        )
    if not get_settings().email_log_links:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="not found",
        )

    try:
        address = normalize_email(email)
    except InvalidEmailAddressError as exc:
        return no_store(await _login_page(request, next_url="/", error=str(exc)))

    try:
        account = await services.accounts.impersonate(address)
    except AccountDeletedError:
        return no_store(
            await _login_page(
                request,
                next_url="/",
                error=f"{address} is a deleted account and cannot be impersonated.",
            )
        )

    log_in(request, str(account.email), customer_id=str(account.customer_id))
    _log.info(
        "staff impersonated account", extra={"account": _masked(str(account.email))}
    )
    return RedirectResponse("/profile", status_code=status.HTTP_303_SEE_OTHER)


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
    before that instant (ADR 0008). A staff password session has no account
    behind it, so there is nothing to stamp.
    """
    _check_csrf(request, csrf)
    customer = session_customer(request)
    if customer is not None:
        await services.accounts.sign_out_everywhere(CustomerId(customer))
    log_out(request)
    return RedirectResponse("/login", status_code=status.HTTP_303_SEE_OTHER)


def _client_subject(request: Request) -> str:
    return client_ip(request, trusted_header=get_settings().client_ip_header)


def _masked(value: str) -> str:
    """A log-safe fragment of an address.

    Authentication events have to be reviewable (OWASP Authentication), and an
    address (email or IP) is personal data that a log is a poor place to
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
        return "/"
    return target
