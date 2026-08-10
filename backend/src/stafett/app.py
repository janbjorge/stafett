from __future__ import annotations

import logging
import os
import secrets
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager
from datetime import timedelta

import httpx2
from fastapi import FastAPI
from pydantic import ValidationError
from starlette.middleware.sessions import SessionMiddleware

from stafett import __version__
from stafett.adapters.api import health, jobs
from stafett.adapters.api import schedules as schedules_api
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
    InMemoryScheduleRepository,
    MemoryBillingRepository,
    PgAccountRepository,
    PgApiTokenRepository,
    PgAttemptHistory,
    PgBillingRepository,
    PgJobReadModel,
    PgLoginTokenRepository,
    PgScheduleRepository,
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
from stafett.domain.schedules.ports import ScheduleRepository
from stafett.domain.schedules.service import ScheduleService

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

# Interactive OpenAPI explorer. Not on /docs: that belongs to the prose
# documentation the sidebar links to. Served by our own route (see
# ``adapters.web.routes``) rather than FastAPI's built-in page, which loads
# Swagger UI from a CDN and inlines its boot call — both refused by the
# dashboard CSP.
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
        "name": "schedules",
        "description": "Cron → HTTP schedules that enqueue delivery jobs on fire.",
    },
    {
        "name": "ops",
        "description": "Operational probes. No authentication required.",
    },
]


def create_app(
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
    schedules: ScheduleRepository | None = None,
    broker: JobEventBroker | None = None,
    lifespan: Lifespan | None = None,
    session_secret: str | None = None,
    require_api_token: bool = False,
    limits: EnqueueLimits | None = None,
    usage: TenantUsagePort | None = None,
) -> FastAPI:
    """Assemble the app.

    Called with no arguments this builds a fully in-memory instance: useful for
    tests and demos, never for the shared free tier (ADR 0005). Live updates are
    unavailable in that mode because there is no Postgres to listen to.

    ``require_api_token`` gates bearer-token enforcement on ``/enqueue`` and
    ``/jobs/{id}``. It is off by default so the in-memory app stays usable with
    no setup, and on for every Postgres deployment.

    ``limits`` turns on enqueue admission control (ADR 0030) for the API path.
    Off by default for the same reason as the token gate; Postgres deployments
    get it from settings in ``production_lifespan``.
    """
    app = FastAPI(
        title="Stafett",
        version=__version__,
        summary="Hosted HTTP delivery: give us a job, we push it where you want.",
        description=API_DESCRIPTION,
        openapi_tags=OPENAPI_TAGS,
        contact={"name": "Stafett", "url": "https://stafett.dev"},
        # Proprietary, not open source (ADR 0026). The schema is public, so this
        # advertises the licence rather than granting one.
        license_info={"name": "Proprietary - All rights reserved"},
        lifespan=lifespan,
        # Both built-in doc pages are off: /docs is the human documentation
        # shell, and the explorer at SWAGGER_URL is served from our own
        # CSP-clean template. The OpenAPI schema itself stays at /openapi.json.
        docs_url=None,
        redoc_url=None,
    )

    backend = queue if queue is not None else InMemoryBackend()

    token_repository = tokens if tokens is not None else MemoryApiTokenRepository()
    schedule_repository = (
        schedules if schedules is not None else InMemoryScheduleRepository()
    )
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
    # Billing gates the API path only (ADR 0039): a tenant over its free cap or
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
    # Cron fires bypass admission control (ADR 0030): a throttled tick would
    # silently drop occurrences, so schedules use the unlimited service.
    schedule_service = ScheduleService(schedule_repository, job_service)
    app.state.job_service = api_job_service
    app.state.schedule_service = schedule_service
    account_service = build_account_service(account_repository, login_token_repository)
    app.state.api_tokens = ApiTokenService(token_repository)
    app.state.login_services = LoginServices(
        accounts=account_service,
        email=email_sender,
        throttle=AuthThrottle(attempt_ledger),
    )
    app.state.require_api_token = require_api_token
    # Also reachable from the API adapter: GET /jobs/{id} streams from the same
    # feed the dashboard uses. None here means that stream falls back to polling.
    app.state.job_events = broker
    app.state.control_plane = ControlPlane(
        jobs=job_service,
        schedules=schedule_service,
        reads=read_model,
        attempts=attempt_log,
        replay=ReplayService(backend),
        tokens=app.state.api_tokens,
        billing=BillingService(billing_repository),
        accounts=account_service,
        broker=broker,
    )

    app.include_router(health.router)
    app.include_router(jobs.router)
    app.include_router(schedules_api.router)
    app.include_router(web_routes.public_router)
    app.include_router(web_routes.router)
    app.mount("/static", ImmutableStaticFiles(directory=STATIC), name="static")

    # Starlette treats the last-added middleware as outermost, so the session
    # is decoded before any route or the header pass runs.
    app.add_middleware(SseSafeGZipMiddleware)
    app.add_middleware(SecurityHeadersMiddleware)
    # Added before SessionMiddleware, so it runs *inside* it and sees the
    # decoded session. Empties anything idle, aged out, or revoked, which is
    # what every existing guard already treats as logged out (ADR 0042).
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
    # Outermost on purpose (ADR 0011): an oversized body is refused before the
    # session is decoded or anything else runs.
    app.add_middleware(RequestSizeLimitMiddleware)
    return app


def create_site_app() -> FastAPI:
    site = FastAPI(
        title="Stafett",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    site.state.public_site_only = True
    site.include_router(health.router)
    site.include_router(web_routes.public_router)
    site.mount("/static", ImmutableStaticFiles(directory=STATIC), name="static")

    site.add_middleware(SseSafeGZipMiddleware)
    site.add_middleware(SecurityHeadersMiddleware)
    site.add_middleware(SessionFreshnessMiddleware)
    site_cookie_name, site_secure_cookie = session_cookie_policy()
    site.add_middleware(
        SessionMiddleware,
        secret_key=secrets.token_urlsafe(32),
        session_cookie=site_cookie_name,
        max_age=SESSION_MAX_AGE_SECONDS,
        same_site="lax",
        https_only=site_secure_cookie,
    )
    site.add_middleware(RequestSizeLimitMiddleware)
    return site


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
    # ephemeral key is harmless and keeps create_app() working with no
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

    Settings may not validate at all — ``create_app()`` runs with no environment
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
    plus a branch here — no route and no service changes (ADR 0037).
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
        # create_app() must work with no environment configured at all.
        return None


@asynccontextmanager
async def production_lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    async with AsyncExitStack() as stack:
        pool = await stack.enter_async_context(open_pool(str(settings.database_url)))

        # LISTEN/NOTIFY needs its own direct, non-pooled session: pgbouncer
        # transaction pooling silently breaks listeners.
        broker = await stack.enter_async_context(open_broker(settings.listener_dsn))

        backend = PgQueuerBackend(pool)
        job_service = JobService(backend)
        billing_repository = PgBillingRepository(pool)
        # Admission control (ADR 0030) is always on for Postgres deployments;
        # schedules keep the unlimited service so cron fires cannot be dropped.
        # The billing gate (ADR 0039) sits inside it, so the cheap counters
        # refuse a flood before the billing lookup runs.
        api_job_service = LimitedJobService(
            BillingGatedJobService(job_service, billing_repository),
            PgTenantUsage(pool),
            EnqueueLimits(
                rate_per_minute=settings.enqueue_rate_per_minute,
                max_active=settings.max_active_jobs_per_tenant,
            ),
        )
        schedule_service = ScheduleService(PgScheduleRepository(pool), job_service)
        token_service = ApiTokenService(PgApiTokenRepository(pool))

        # One pooled client for the provider, like callback delivery: never one
        # per message.
        email_client = await stack.enter_async_context(
            httpx2.AsyncClient(timeout=EMAIL_TIMEOUT_SECONDS)
        )
        account_service = build_account_service(
            PgAccountRepository(pool),
            PgLoginTokenRepository(pool),
        )
        login = LoginServices(
            accounts=account_service,
            email=build_email_sender(settings, email_client),
            # Postgres-backed, so the budget is shared by every gunicorn worker
            # rather than multiplied by them (ADR 0042).
            throttle=AuthThrottle(PgAuthAttempts(pool)),
        )

        app.state.login_services = login
        app.state.job_service = api_job_service
        app.state.schedule_service = schedule_service
        app.state.api_tokens = token_service
        # Postgres deployments are the ones that can be reached from the
        # internet, so the API is credentialed there.
        app.state.require_api_token = True
        app.state.job_events = broker
        app.state.control_plane = ControlPlane(
            jobs=job_service,
            schedules=schedule_service,
            reads=PgJobReadModel(pool),
            attempts=PgAttemptHistory(pool),
            replay=ReplayService(backend),
            tokens=token_service,
            billing=BillingService(billing_repository),
            accounts=account_service,
            broker=broker,
        )
        yield


app = create_app(lifespan=production_lifespan)
site_app = create_site_app()
# Preview / demo on Fly without Postgres. State lives in this process only:
# auto-stop or restart wipes jobs and API tokens, and nothing delivers callbacks
# until a real queue + worker are attached. Default limits apply: the preview
# is public, and in-process state makes flooding cheap.
memory_app = create_app(require_api_token=True, limits=EnqueueLimits())

# Import time is the right moment for a gunicorn deployment: workers import
# this module after they fork (ADR 0044). Only the apps this module serves get
# instrumented — an app built by create_app() elsewhere is a test or a demo,
# and instrumenting it would export from a process that never asked for it.
if configure_observability(service_name=API_SERVICE_NAME):
    instrument_app(app)
    instrument_app(site_app)
    instrument_app(memory_app)
