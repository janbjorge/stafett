from __future__ import annotations

import logging
import os
import secrets
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta
from urllib.parse import urlsplit

import httpx2
from fastapi import FastAPI
from pydantic import ValidationError
from starlette.middleware.gzip import GZipMiddleware
from starlette.middleware.sessions import SessionMiddleware
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp

from stafett import __version__
from stafett.adapters.api import health
from stafett.adapters.email.local import (
    LoggingEmailSender,
    UnconfiguredEmailSender,
)
from stafett.adapters.email.resend import ResendEmailSender
from stafett.adapters.observability import (
    API_SERVICE_NAME,
    configure_observability,
    instrument_app,
)
from stafett.adapters.persistence import (
    PgAccountRepository,
    PgLoginTokenRepository,
    open_pool,
)
from stafett.adapters.persistence.accounts import (
    MemoryAccountRepository,
    MemoryLoginTokenRepository,
)
from stafett.adapters.persistence.auth_attempts import (
    MemoryAuthAttempts,
    PgAuthAttempts,
)
from stafett.adapters.web import charts
from stafett.adapters.web import routes as web_routes
from stafett.adapters.web.deps import ControlPlane, LoginServices
from stafett.adapters.web.hosts import HostRouter
from stafett.adapters.web.middleware import (
    ImmutableStaticFiles,
    RequestSizeLimitMiddleware,
    SecurityHeadersMiddleware,
)
from stafett.adapters.web.session_guard import SessionFreshnessMiddleware
from stafett.adapters.web.templating import STATIC
from stafett.config import Settings, get_settings
from stafett.domain.accounts import (
    AccountRepository,
    AccountService,
    LoginTokenRepository,
)
from stafett.domain.email import EmailSender
from stafett.domain.ratelimit import AuthAttemptPort, AuthThrottle

_log = logging.getLogger(__name__)

Lifespan = Callable[[FastAPI], AbstractAsyncContextManager[None]]

# Session cookie name. Distinct from any API credential so the two can never be
# confused in a proxy log.
SESSION_COOKIE = "stafett_session"

# The same cookie where TLS is in play. The ``__Host-`` prefix is a browser-
# enforced contract: the cookie must be Secure, must have Path=/, and must carry
# no Domain, which together stop a sibling subdomain — or anything that ever
# gets to speak plain HTTP for this host — from writing a session cookie we
# would then trust. Starlette already sets Path=/ and no Domain, so the prefix
# costs nothing but the name.
SECURE_SESSION_COOKIE = f"__Host-{SESSION_COOKIE}"

# Operator sessions are short-lived by design: the portal can delete an
# account, so an unattended browser should not stay logged in indefinitely.
# This is the absolute ceiling; idle expiry is shorter and lives in
# ``adapters/web/session_guard.py``.
SESSION_MAX_AGE_SECONDS = 12 * 60 * 60

# Whole-request bound on a call to the email provider. Somebody is waiting on
# a form submit, so this is far shorter than callback delivery's budget: a
# provider that has not answered by now is not going to answer usefully.
EMAIL_TIMEOUT_SECONDS = 10.0


@dataclass(frozen=True, slots=True)
class Services:
    """Everything the control plane is assembled from.

    Built once per process: against Postgres in production, in memory for
    tests and the preview.
    """

    login: LoginServices
    control_plane: ControlPlane


def build_services(
    *,
    accounts: AccountRepository | None = None,
    login_tokens: LoginTokenRepository | None = None,
    email: EmailSender | None = None,
    auth_attempts: AuthAttemptPort | None = None,
) -> Services:
    """Wire adapters to domain ports (ADR 0007).

    Called with no arguments this builds a fully in-memory set: useful for tests
    and the preview.
    """
    account_repository = accounts if accounts is not None else MemoryAccountRepository()
    login_token_repository = (
        login_tokens if login_tokens is not None else MemoryLoginTokenRepository()
    )
    # No provider unless one is passed in: this app is assembled for tests and
    # demos, where sending real mail would be the surprising behaviour.
    email_sender = email if email is not None else UnconfiguredEmailSender()
    attempt_ledger = (
        auth_attempts if auth_attempts is not None else MemoryAuthAttempts()
    )

    account_service = build_account_service(account_repository, login_token_repository)
    return Services(
        login=LoginServices(
            accounts=account_service,
            email=email_sender,
            throttle=AuthThrottle(attempt_ledger),
        ),
        control_plane=ControlPlane(accounts=account_service),
    )


def create_control_app(
    services: Services | None = None,
    *,
    lifespan: Lifespan | None = None,
    session_secret: str | None = None,
) -> FastAPI:
    """The control plane, served at the root of its own origin (ADR 0008).

    It owns the session, and therefore ``/login``, ``/login/verify``, and
    ``/logout``: the cookie is ``__Host-`` prefixed, so no
    sibling origin can read or write it.

    ``services`` is left out only by a deployment that populates state from its
    lifespan; anything else passes a set, and ``None`` with no lifespan means a
    fresh in-memory one.
    """
    if services is None and lifespan is None:
        services = build_services()
    app = FastAPI(
        title="Stafett control plane",
        version=__version__,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    if services is not None:
        install_control_state(app, services)

    app.include_router(health.router)
    app.include_router(web_routes.router)
    app.mount("/static", ImmutableStaticFiles(directory=STATIC), name="static")

    # Starlette treats the last-added middleware as outermost, so the session
    # is decoded before any route or the header pass runs.
    app.add_middleware(GZipMiddleware)
    app.add_middleware(SecurityHeadersMiddleware)
    # Added before SessionMiddleware, so it runs *inside* it and sees the
    # decoded session. Empties anything idle, aged out, or revoked, which is
    # what every existing guard already treats as logged out (ADR 0008).
    app.add_middleware(SessionFreshnessMiddleware)
    cookie_name, secure_cookie = session_cookie_policy()
    app.add_middleware(
        SessionMiddleware,
        secret_key=_session_secret(session_secret),
        session_cookie=cookie_name,
        max_age=SESSION_MAX_AGE_SECONDS,
        # Lax rather than Strict: a login link arrives from a mail client, which
        # is a cross-site top-level navigation, and Strict would drop the cookie
        # on exactly that hop. Lax still blocks cross-site POSTs, and the CSRF
        # token covers the rest.
        same_site="lax",
        https_only=secure_cookie,
    )
    # Outermost on purpose (ADR 0004): an oversized body is refused before the
    # session is decoded or anything else runs.
    app.add_middleware(RequestSizeLimitMiddleware)
    return app


def create_site_app() -> FastAPI:
    """The public marketing site and prose docs.

    Deliberately cookie-free: it carries no session middleware at all, so
    stafett.dev never issues a ``Set-Cookie``. Every route here renders without
    a CSRF token, and the session helpers degrade to an empty mapping
    (``adapters/web/session.read_session``).
    """
    site = FastAPI(
        title="Stafett",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    site.include_router(health.router)
    site.include_router(web_routes.public_router)
    site.mount("/static", ImmutableStaticFiles(directory=STATIC), name="static")
    charts_dir = charts.directory()
    if charts_dir is not None:
        # Plain StaticFiles: index.yaml changes with every chart release, so it
        # keeps the no-store default instead of the immutable asset cache.
        site.mount("/charts", StaticFiles(directory=charts_dir), name="charts")

    site.add_middleware(GZipMiddleware)
    site.add_middleware(SecurityHeadersMiddleware)
    site.add_middleware(RequestSizeLimitMiddleware)
    return site


def create_web_app(*, control: ASGIApp, site: ASGIApp) -> HostRouter:
    """One process serving the configured origins, picked by Host (ADR 0008).

    The control plane owns the lifespan and wins any host collision, since the
    site origin falls back to it when unset.
    """
    settings = _settings_or_none()
    routes: dict[str, ASGIApp] = {}
    if settings is not None:
        for origin, child in (
            (settings.app_base_url, control),
            (settings.site_origin, site),
        ):
            host = urlsplit(origin).hostname if origin else None
            if host is not None:
                routes.setdefault(host, child)
    if not routes:
        _log.warning(
            "No origins configured, so every host falls through to the public "
            "site. Set STAFETT_APP_BASE_URL and STAFETT_SITE_BASE_URL."
        )
    return HostRouter(routes=routes, default=site, primary=control)


def install_control_state(app: FastAPI, services: Services) -> None:
    app.state.control_plane = services.control_plane
    app.state.login_services = services.login


def session_cookie_policy(settings: Settings | None = None) -> tuple[str, bool]:
    """The cookie name and ``Secure`` flag this deployment should use.

    One function so the control plane and the public site cannot drift: two
    apps issuing cookies under the same name with different attributes is a
    session bug that only shows up in a browser.
    """
    resolved = settings if settings is not None else _settings_or_none()
    secure = resolved.secure_cookies if resolved is not None else False
    return (SECURE_SESSION_COOKIE if secure else SESSION_COOKIE), secure


def _session_secret(explicit: str | None) -> str:
    if explicit is not None:
        return explicit

    settings = _settings_or_none()
    if settings is not None and settings.session_secret is not None:
        return settings.session_secret.get_secret_value()

    # No usable secret. Normally that means the control plane cannot be logged
    # into anyway (config requires the password and secret together), so an
    # ephemeral key is harmless and keeps the factories working with no
    # environment at all.
    #
    # But _settings_or_none() also returns None when settings fail to validate
    # for an *unrelated* missing field, and then a perfectly good
    # STAFETT_SESSION_SECRET is ignored. Cookies get signed with a key that dies
    # with the process, so every restart silently invalidates live sessions and
    # login looks broken for a reason that has nothing to do with the session.
    # Say so rather than failing mutely.
    if settings is None and os.environ.get("STAFETT_SESSION_SECRET"):
        _log.warning(
            "Settings could not be loaded, so operator sessions are signed with "
            "an ephemeral key: existing session cookies are rejected and will not "
            "survive a restart. Check the required environment variables."
        )
    return secrets.token_urlsafe(32)


def build_account_service(
    accounts: AccountRepository,
    login_tokens: LoginTokenRepository,
) -> AccountService:
    """Assemble passwordless login from settings, falling back to the defaults.

    Settings may not validate at all — ``build_services()`` runs with no environment
    — and the link lifetime is not worth failing over, so the domain's defaults
    stand in.
    """
    settings = _settings_or_none()
    if settings is None:
        return AccountService(accounts=accounts, logins=login_tokens)
    return AccountService(
        accounts=accounts,
        logins=login_tokens,
        ttl=timedelta(minutes=settings.login_link_ttl_minutes),
        signup_enabled=settings.signup_enabled,
    )


def build_email_sender(settings: Settings, client: httpx2.AsyncClient) -> EmailSender:
    """Pick the outbound email adapter this deployment is configured for.

    One place decides, so swapping Resend for another provider is a new adapter
    plus a branch here — no route and no service changes (ADR 0008).
    """
    if settings.resend_api_key is not None:
        assert settings.email_from is not None, "config requires it alongside the key"
        return ResendEmailSender(
            client=client,
            api_key=settings.resend_api_key.get_secret_value(),
            sender=settings.email_from,
        )
    if settings.email_log_links:
        _log.warning(
            "STAFETT_EMAIL_LOG_LINKS is set: login links are written to the log "
            "instead of being emailed. Development only."
        )
        return LoggingEmailSender()
    return UnconfiguredEmailSender()


def _settings_or_none() -> Settings | None:
    try:
        return get_settings()
    except ValidationError:
        # The factories must work with no environment configured at all.
        return None


@asynccontextmanager
async def open_production_services() -> AsyncIterator[Services]:
    """Open every Postgres-backed collaborator for one process."""
    settings = get_settings()
    async with AsyncExitStack() as stack:
        pool = await stack.enter_async_context(open_pool(str(settings.database_url)))

        # One pooled client for the provider: never one per message.
        email_client = await stack.enter_async_context(
            httpx2.AsyncClient(timeout=EMAIL_TIMEOUT_SECONDS)
        )

        yield build_services(
            accounts=PgAccountRepository(pool),
            login_tokens=PgLoginTokenRepository(pool),
            email=build_email_sender(settings, email_client),
            # Postgres-backed, so the budget is shared by every gunicorn worker
            # rather than multiplied by them (ADR 0008).
            auth_attempts=PgAuthAttempts(pool),
        )


@asynccontextmanager
async def control_lifespan(app: FastAPI) -> AsyncIterator[None]:
    async with open_production_services() as services:
        install_control_state(app, services)
        yield


control_app = create_control_app(lifespan=control_lifespan)
site_app = create_site_app()
# The web service: site and control plane in one process, split by host.
web_app = create_web_app(control=control_app, site=site_app)

# Import time is the right moment for a gunicorn deployment: workers import
# this module after they fork (ADR 0008). Only the apps this module serves get
# instrumented — an app built by a factory elsewhere is a test or a demo, and
# instrumenting it would export from a process that never asked for it.
if configure_observability(service_name=API_SERVICE_NAME):
    instrument_app(control_app)
    instrument_app(site_app)
