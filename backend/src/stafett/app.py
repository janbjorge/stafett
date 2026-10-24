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
from starlette.middleware.sessions import SessionMiddleware
from starlette.types import ASGIApp

from stafett import __version__
from stafett.adapters.api import health, jobs
from stafett.adapters.email.local import (
    LoggingEmailSender,
    UnconfiguredEmailSender,
)
from stafett.adapters.email.resend import ResendEmailSender
from stafett.adapters.events import JobEventBroker, open_broker
from stafett.adapters.observability import (
    API_SERVICE_NAME,
    configure_observability,
    instrument_app,
)
from stafett.adapters.persistence import (
    MemoryBillingRepository,
    PgAccountRepository,
    PgApiTokenRepository,
    PgAttemptHistory,
    PgBillingRepository,
    PgJobReadModel,
    PgLoginTokenRepository,
    PgTenantUsage,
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
from stafett.adapters.persistence.tokens import MemoryApiTokenRepository
from stafett.adapters.queue import InMemoryBackend, PgQueuerBackend
from stafett.adapters.queue.memory import InMemoryAttemptHistory, InMemoryTenantUsage
from stafett.adapters.queue.memory_reads import InMemoryJobReadModel
from stafett.adapters.web import routes as web_routes
from stafett.adapters.web.deps import ControlPlane, LoginServices
from stafett.adapters.web.hosts import HostRouter
from stafett.adapters.web.middleware import (
    ImmutableStaticFiles,
    RequestSizeLimitMiddleware,
    SecurityHeadersMiddleware,
    SseSafeGZipMiddleware,
)
from stafett.adapters.web.session_guard import SessionFreshnessMiddleware
from stafett.adapters.web.templating import STATIC
from stafett.config import Settings, get_settings
from stafett.domain.accounts import (
    AccountRepository,
    AccountService,
    LoginTokenRepository,
)
from stafett.domain.auth import ApiTokenRepository, ApiTokenService
from stafett.domain.billing import (
    BillingGatedJobService,
    BillingPort,
    BillingService,
)
from stafett.domain.email import EmailSender
from stafett.domain.jobs.limits import EnqueueLimits, LimitedJobService
from stafett.domain.jobs.ports.input import JobServicePort
from stafett.domain.jobs.ports.output import (
    AttemptHistoryPort,
    JobReadPort,
    QueueBackend,
    TenantUsagePort,
)
from stafett.domain.jobs.service import JobService, ReplayService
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

# Operator sessions are short-lived by design: the dashboard can revoke API
# tokens and replay traffic, so an unattended browser should not stay logged in
# indefinitely. This is the absolute ceiling; idle expiry is shorter and lives
# in ``adapters/web/session_guard.py``.
SESSION_MAX_AGE_SECONDS = 12 * 60 * 60

# Whole-request bound on a call to the email provider. Somebody is waiting on
# a form submit, so this is far shorter than callback delivery's budget: a
# provider that has not answered by now is not going to answer usefully.
EMAIL_TIMEOUT_SECONDS = 10.0

# Interactive OpenAPI explorer, on the API origin beside the schema it loads.
# Not on /docs: that belongs to the prose documentation, which the public site
# serves. Served by our own route (see ``adapters.web.routes.public``) rather
# than FastAPI's built-in page, which loads Swagger UI from a CDN and inlines
# its boot call — both refused by the CSP.
SWAGGER_URL = "/api-docs"

API_DESCRIPTION = """\
Stafett is a hosted HTTP delivery queue. `POST /enqueue` a payload and an HTTPS
`url`; Stafett stores the job and POSTs it to that destination with retries,
exponential backoff, and [Standard Webhooks](https://www.standardwebhooks.com/)
signing, then holds anything that runs out of attempts in a replayable
dead-letter queue. The destination can be your app or a third-party API —
pass auth in `headers` when the remote expects it.

Deliveries typically arrive **exactly once**. When an attempt fails in a way
Stafett cannot verify (a timeout, or a dropped connection after the request
went out), we retry rather than risk losing the job, so the same job can
occasionally arrive more than once (at-least-once). The `webhook-id` header is
the job id and is a stable idempotency key across retries.

Authenticate with a tenant API token (`Authorization: Bearer stf_…`) created in
the control plane.
"""

OPENAPI_TAGS = [
    {
        "name": "jobs",
        "description": "Enqueue jobs and poll their delivery status.",
    },
    {
        "name": "ops",
        "description": "Operational probes. No authentication required.",
    },
]


@dataclass(frozen=True, slots=True)
class Services:
    """Everything the two HTTP surfaces are assembled from.

    Built once and shared, because the control plane and the API are separate
    apps (ADR 0008) that still act on one queue, one token store, and one
    account store. In production each process builds its own set against the
    same Postgres; in tests and the in-memory preview one set is handed to both
    apps so a token minted in the dashboard authenticates against the API.
    """

    # The API path only: billing-gated (ADR 0002) and, where configured, rate
    # limited (ADR 0004). The control plane holds the ungated service, so a
    # replay of already-accepted work is never refused by an enqueue budget.
    api_jobs: JobServicePort
    api_tokens: ApiTokenService
    login: LoginServices
    control_plane: ControlPlane
    require_api_token: bool
    # None when no Postgres listener is available. Both apps degrade to polling.
    broker: JobEventBroker | None = None


def build_services(
    queue: QueueBackend | None = None,
    *,
    reads: JobReadPort | None = None,
    attempts: AttemptHistoryPort | None = None,
    tokens: ApiTokenRepository | None = None,
    accounts: AccountRepository | None = None,
    login_tokens: LoginTokenRepository | None = None,
    email: EmailSender | None = None,
    auth_attempts: AuthAttemptPort | None = None,
    billing: BillingPort | None = None,
    broker: JobEventBroker | None = None,
    require_api_token: bool = False,
    limits: EnqueueLimits | None = None,
    usage: TenantUsagePort | None = None,
) -> Services:
    """Wire adapters to domain ports (ADR 0007).

    Called with no arguments this builds a fully in-memory set: useful for tests
    and demos, never for the shared free tier (ADR 0001). Live updates are
    unavailable in that mode because there is no Postgres to listen to.

    ``require_api_token`` gates bearer-token enforcement on ``/enqueue`` and
    ``/jobs/{id}``. It is off by default so the in-memory app stays usable with
    no setup, and on for every Postgres deployment.

    ``limits`` turns on enqueue admission control (ADR 0004) for the API path.
    Off by default for the same reason as the token gate; Postgres deployments
    get it from settings in ``open_production_services``.
    """
    backend = queue if queue is not None else InMemoryBackend()

    token_repository = tokens if tokens is not None else MemoryApiTokenRepository()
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
    billing_repository = billing if billing is not None else MemoryBillingRepository()

    if isinstance(backend, InMemoryBackend):
        # The in-memory backend records its own attempts, so history and reads
        # both come from it unless a Postgres adapter was passed in.
        attempt_log = attempts or InMemoryAttemptHistory(backend)
        read_model = reads or InMemoryJobReadModel(backend)
    elif reads is None or attempts is None:
        raise ValueError(
            "a read model and an attempt history are required for non "
            "in-memory backends"
        )
    else:
        attempt_log, read_model = attempts, reads

    job_service = JobService(backend)
    # Billing gates the API path only (ADR 0002): a tenant over its free cap or
    # past due is refused a new enqueue, while work already queued delivers.
    api_job_service: JobServicePort = BillingGatedJobService(
        job_service, billing_repository
    )
    if limits is not None:
        if usage is None:
            if not isinstance(backend, InMemoryBackend):
                raise ValueError(
                    "limits need a tenant usage adapter for non in-memory backends"
                )
            usage = InMemoryTenantUsage(backend)
        # Outside the billing gate, so a flooding tenant is turned away by the
        # cheap counter before the billing lookup runs.
        api_job_service = LimitedJobService(api_job_service, usage, limits)

    account_service = build_account_service(account_repository, login_token_repository)
    token_service = ApiTokenService(token_repository)
    return Services(
        api_jobs=api_job_service,
        api_tokens=token_service,
        login=LoginServices(
            accounts=account_service,
            email=email_sender,
            throttle=AuthThrottle(attempt_ledger),
        ),
        control_plane=ControlPlane(
            jobs=job_service,
            reads=read_model,
            attempts=attempt_log,
            replay=ReplayService(backend),
            tokens=token_service,
            billing=BillingService(billing_repository),
            accounts=account_service,
            broker=broker,
        ),
        require_api_token=require_api_token,
        broker=broker,
    )


def create_control_app(
    services: Services | None = None,
    *,
    lifespan: Lifespan | None = None,
    session_secret: str | None = None,
) -> FastAPI:
    """The control plane, served at the root of its own origin (ADR 0008).

    It owns the session, and therefore ``/login``, ``/login/verify``,
    ``/logout``, and the SSE feed: the cookie is ``__Host-`` prefixed, so no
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
        # No public schema here: the API lives on its own origin and publishes
        # its own.
        openapi_url=None,
    )
    if services is not None:
        install_control_state(app, services)

    app.include_router(health.router)
    app.include_router(web_routes.router)
    app.mount("/static", ImmutableStaticFiles(directory=STATIC), name="static")

    # Starlette treats the last-added middleware as outermost, so the session
    # is decoded before any route or the header pass runs.
    app.add_middleware(SseSafeGZipMiddleware)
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


def create_api_app(
    services: Services | None = None,
    *,
    lifespan: Lifespan | None = None,
) -> FastAPI:
    """The job API and its OpenAPI schema, on their own origin (ADR 0008).

    No ``SessionMiddleware``: every caller here presents a bearer token, so a
    cookie would be a liability rather than a credential.

    ``services`` follows the same rule as ``create_control_app``.
    """
    if services is None and lifespan is None:
        services = build_services()
    app = FastAPI(
        title="Stafett",
        version=__version__,
        summary="Hosted HTTP delivery: give us a job, we push it where you want.",
        description=API_DESCRIPTION,
        openapi_tags=OPENAPI_TAGS,
        contact={"name": "Stafett", "url": "https://stafett.dev"},
        # Proprietary, not open source (ADR 0001). The schema is public, so this
        # advertises the licence rather than granting one.
        license_info={"name": "Proprietary - All rights reserved"},
        lifespan=lifespan,
        # Both built-in doc pages are off: the explorer at SWAGGER_URL is served
        # from our own CSP-clean template, because FastAPI's loads Swagger UI
        # from a CDN and inlines its boot call. The schema stays at
        # /openapi.json.
        docs_url=None,
        redoc_url=None,
    )
    if services is not None:
        install_api_state(app, services)

    app.include_router(health.router)
    app.include_router(jobs.router)
    app.include_router(web_routes.api_docs_router)
    app.mount("/static", ImmutableStaticFiles(directory=STATIC), name="static")

    app.add_middleware(SseSafeGZipMiddleware)
    app.add_middleware(SecurityHeadersMiddleware)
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

    site.add_middleware(SseSafeGZipMiddleware)
    site.add_middleware(SecurityHeadersMiddleware)
    site.add_middleware(RequestSizeLimitMiddleware)
    return site


def create_web_app(
    *,
    control: ASGIApp,
    site: ASGIApp,
    api: ASGIApp | None = None,
) -> HostRouter:
    """One process serving the configured origins, picked by Host (ADR 0008).

    ``api`` is passed only by the in-memory preview, where a separate Machine
    could not see tokens minted in this one's memory. The Postgres deployment
    runs the API as its own service and leaves it out.

    The control plane owns the lifespan and wins any host collision, since the
    site and API origins both fall back to it when unset.
    """
    settings = _settings_or_none()
    routes: dict[str, ASGIApp] = {}
    if settings is not None:
        for origin, child in (
            (settings.app_base_url, control),
            (settings.api_origin, api),
            (settings.site_origin, site),
        ):
            host = urlsplit(origin).hostname if origin else None
            if host is not None and child is not None:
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
    app.state.job_events = services.broker


def install_api_state(app: FastAPI, services: Services) -> None:
    app.state.job_service = services.api_jobs
    app.state.api_tokens = services.api_tokens
    app.state.require_api_token = services.require_api_token
    # GET /jobs/{id} streams from the same feed the dashboard uses. None here
    # means that stream falls back to polling.
    app.state.job_events = services.broker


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
    """Open every Postgres-backed collaborator for one process.

    Each service builds its own set (ADR 0008), so the control plane and the
    API each hold a pool and a LISTEN connection. That is deliberate: the
    listener cannot be shared across processes, and both surfaces stream from
    the change feed.
    """
    settings = get_settings()
    async with AsyncExitStack() as stack:
        pool = await stack.enter_async_context(open_pool(str(settings.database_url)))

        # LISTEN/NOTIFY needs its own direct, non-pooled session: pgbouncer
        # transaction pooling silently breaks listeners.
        broker = await stack.enter_async_context(open_broker(settings.listener_dsn))

        # One pooled client for the provider, like callback delivery: never one
        # per message.
        email_client = await stack.enter_async_context(
            httpx2.AsyncClient(timeout=EMAIL_TIMEOUT_SECONDS)
        )

        yield build_services(
            PgQueuerBackend(pool),
            reads=PgJobReadModel(pool),
            attempts=PgAttemptHistory(pool),
            tokens=PgApiTokenRepository(pool),
            accounts=PgAccountRepository(pool),
            login_tokens=PgLoginTokenRepository(pool),
            email=build_email_sender(settings, email_client),
            # Postgres-backed, so the budget is shared by every gunicorn worker
            # rather than multiplied by them (ADR 0008).
            auth_attempts=PgAuthAttempts(pool),
            billing=PgBillingRepository(pool),
            broker=broker,
            # Postgres deployments are the ones that can be reached from the
            # internet, so the API is credentialed there.
            require_api_token=True,
            # Admission control (ADR 0004) is always on for Postgres
            # deployments. The billing gate (ADR 0002) sits inside it, so the
            # cheap counters refuse a flood before the billing lookup runs.
            limits=EnqueueLimits(
                rate_per_minute=settings.enqueue_rate_per_minute,
                max_active=settings.max_active_jobs_per_tenant,
            ),
            usage=PgTenantUsage(pool),
        )


@asynccontextmanager
async def control_lifespan(app: FastAPI) -> AsyncIterator[None]:
    async with open_production_services() as services:
        install_control_state(app, services)
        yield


@asynccontextmanager
async def api_lifespan(app: FastAPI) -> AsyncIterator[None]:
    async with open_production_services() as services:
        install_api_state(app, services)
        yield


control_app = create_control_app(lifespan=control_lifespan)
site_app = create_site_app()
api_app = create_api_app(lifespan=api_lifespan)
# The web service: site and control plane in one process, split by host.
web_app = create_web_app(control=control_app, site=site_app)

# Preview / demo on Fly without Postgres. State lives in this process only:
# auto-stop or restart wipes jobs and API tokens, and nothing delivers callbacks
# until a real queue + worker are attached. Default limits apply: the preview
# is public, and in-process state makes flooding cheap.
#
# All three origins are served from this one process, because two Machines
# cannot share in-process state: a token minted in the dashboard has to be the
# same object the API authenticates against. The API moves to its own service
# at the Postgres cutover.
_memory_services = build_services(require_api_token=True, limits=EnqueueLimits())
memory_control_app = create_control_app(_memory_services)
memory_api_app = create_api_app(_memory_services)
memory_web_app = create_web_app(
    control=memory_control_app,
    site=create_site_app(),
    api=memory_api_app,
)

# Import time is the right moment for a gunicorn deployment: workers import
# this module after they fork (ADR 0008). Only the apps this module serves get
# instrumented — an app built by a factory elsewhere is a test or a demo, and
# instrumenting it would export from a process that never asked for it.
if configure_observability(service_name=API_SERVICE_NAME):
    instrument_app(control_app)
    instrument_app(site_app)
    instrument_app(api_app)
    instrument_app(memory_control_app)
    instrument_app(memory_api_app)
