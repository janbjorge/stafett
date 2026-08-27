"""Helpers for driving the control plane in tests.

A plain module rather than a ``conftest.py`` fixture set, following
``tests/engine_state.py``: a scoped test run should import what it uses, not
inherit it.

``two_tenants`` is the important one. Tenant isolation cannot be tested with a
single account — the property is "A cannot see B", so both have to exist, on the
same queue and the same account store. Anything less proves only that separate
processes are separate.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Iterator
from dataclasses import dataclass

import pytest
from fastapi.testclient import TestClient

from stafett.adapters.email.local import MemoryEmailSender
from stafett.adapters.persistence.accounts import (
    MemoryAccountRepository,
    MemoryLoginTokenRepository,
)
from stafett.adapters.persistence.billing import MemoryBillingRepository
from stafett.adapters.queue import InMemoryBackend
from stafett.app import Services, build_services, create_api_app, create_control_app
from stafett.config import get_settings
from stafett.domain.email import EmailAddress
from stafett.domain.jobs.models import Job, JobId, JobStatus, TenantId

OPERATOR_PASSWORD = "operator-test-password"
SESSION_SECRET = "session-test-secret-with-enough-entropy"

# The configured origin login links point at. Tests read the link out of the
# captured message, so this has to match what the app is told to build.
BASE_URL = "https://stafett.test"

# TestClient's own origin. HTTPS so a Secure cookie is actually stored and sent
# back; over http:// the client would silently drop it and every authenticated
# assertion would fail for the wrong reason.
CLIENT_ORIGIN = "https://testserver"

FIRST_ADDRESS = "one@example.com"
SECOND_ADDRESS = "two@example.com"


def login_settings(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Environment for a control plane with both ways in enabled.

    Use from an autouse fixture in the test module:

        @pytest.fixture(autouse=True)
        def _settings(monkeypatch):
            yield from login_settings(monkeypatch)
    """
    monkeypatch.setenv(
        "STAFETT_DATABASE_URL", "postgresql://u:p@localhost:5432/stafett"
    )
    monkeypatch.setenv("STAFETT_SIGNING_SECRET", "whsec_test")
    monkeypatch.setenv("STAFETT_OPERATOR_PASSWORD", OPERATOR_PASSWORD)
    monkeypatch.setenv("STAFETT_SESSION_SECRET", SESSION_SECRET)
    monkeypatch.setenv("STAFETT_APP_BASE_URL", BASE_URL)
    # A MemoryEmailSender is injected into every app built here, so nothing is
    # written anywhere; this only tells the config that email login is on.
    monkeypatch.setenv("STAFETT_EMAIL_LOG_LINKS", "true")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def client(**kwargs: object) -> TestClient:
    """A control-plane client. Its routes sit at the root (ADR 0047)."""
    return control_client(build_services(**kwargs))  # type: ignore[arg-type]


def control_client(services: Services) -> TestClient:
    return TestClient(
        create_control_app(services, session_secret=SESSION_SECRET),
        base_url=CLIENT_ORIGIN,
        follow_redirects=False,
    )


def api_client(services: Services) -> TestClient:
    """A job-API client over the same services as the dashboard.

    Two apps, one set of collaborators: that is what production has, one origin
    per surface over one Postgres, and it is the only shape in which a token
    minted in the dashboard can authenticate an enqueue.
    """
    return TestClient(
        create_api_app(services),
        base_url=CLIENT_ORIGIN,
        follow_redirects=False,
    )


def csrf_from(html: str) -> str:
    match = re.search(r'name="csrf" value="([^"]+)"', html)
    assert match is not None, "no CSRF token rendered"
    return match.group(1)


def log_in_with_password(session: TestClient) -> TestClient:
    """Staff login (ADR 0022). Acts as the default tenant."""
    csrf = csrf_from(session.get("/login").text)
    response = session.post(
        "/login", data={"password": OPERATOR_PASSWORD, "csrf": csrf}
    )
    assert response.status_code == 303, response.text
    return session


def request_link(session: TestClient, address: str, *, next_url: str = "/") -> None:
    csrf = csrf_from(session.get("/login").text)
    response = session.post(
        "/login", data={"email": address, "csrf": csrf, "next": next_url}
    )
    assert response.status_code == 200, response.text


def link_path(email: MemoryEmailSender) -> str:
    """The verify URL from the newest message, as a path this client can GET."""
    message = email.last
    assert message is not None, "no email was sent"
    match = re.search(rf"{BASE_URL}(/login/verify\S+)", message.text)
    assert match is not None, f"no login link in:\n{message.text}"
    return match.group(1)


def log_in_as(session: TestClient, email: MemoryEmailSender, address: str) -> str:
    """Run the whole magic-link flow. Returns the verify path, for replay tests."""
    request_link(session, address)
    path = link_path(email)
    response = session.get(path)
    assert response.status_code == 303, response.text
    return path


def issue_api_token(session: TestClient) -> str:
    """Create an API token through the dashboard, returning its one-time secret."""
    csrf = csrf_from(session.get("/tokens").text)
    body = session.post("/tokens", data={"name": "test", "csrf": csrf}).text
    match = re.search(r"(stf_[A-Za-z0-9_\-]+)", body)
    assert match is not None, "the created secret was not rendered"
    return match.group(1)


def enqueue(session: TestClient, token: str, url: str) -> str:
    """Enqueue through the public API as the tenant that owns ``token``."""
    response = session.post(
        "/enqueue",
        json={"url": url},
        headers={"authorization": f"Bearer {token}"},
    )
    assert response.status_code == 202, response.text
    job_id = response.json()["id"]
    assert isinstance(job_id, str)
    return job_id


@dataclass(frozen=True, slots=True)
class Tenant:
    """One logged-in customer and the handles needed to act as them.

    Two clients, because the dashboard and the API are separate origins
    (ADR 0047): ``session`` carries the cookie, ``api`` carries the bearer
    token. They share one set of services, so what one writes the other sees.
    """

    session: TestClient
    api: TestClient
    address: str
    token: str
    tenant_id: TenantId


@dataclass(frozen=True, slots=True)
class TwoTenants:
    """Two accounts sharing one queue and one account store."""

    first: Tenant
    second: Tenant
    backend: InMemoryBackend
    billing: MemoryBillingRepository
    email: MemoryEmailSender


def two_tenants(
    *,
    first: str = FIRST_ADDRESS,
    second: str = SECOND_ADDRESS,
) -> TwoTenants:
    """Build two customer sessions against shared storage.

    Everything that could hold one tenant's data is shared between the two
    apps, because the interesting failure is a query that forgets its filter —
    not two processes that never met. ``require_api_token=True`` matters for the
    same reason: with the token gate off every API caller resolves to the
    default tenant, and a cross-tenant test would pass without proving anything.

    Synchronous, so it cannot be called from inside a running event loop.
    """
    email = MemoryEmailSender()
    backend = InMemoryBackend()
    accounts = MemoryAccountRepository()
    logins = MemoryLoginTokenRepository()
    billing = MemoryBillingRepository()

    def session_for(address: str) -> Tenant:
        services = build_services(
            queue=backend,
            accounts=accounts,
            login_tokens=logins,
            billing=billing,
            email=email,
            require_api_token=True,
        )
        session = control_client(services)
        log_in_as(session, email, address)
        account = asyncio.run(accounts.find_by_email(EmailAddress(address)))
        assert account is not None, "login did not create an account"
        return Tenant(
            session=session,
            api=api_client(services),
            address=address,
            token=issue_api_token(session),
            tenant_id=account.tenant_id,
        )

    return TwoTenants(
        first=session_for(first),
        second=session_for(second),
        backend=backend,
        billing=billing,
        email=email,
    )


def seed_dead_job(backend: InMemoryBackend, tenant_id: TenantId, url: str) -> JobId:
    """Store a job that has already exhausted its retries, for DLQ tests."""
    job = Job(tenant_id=tenant_id, url=url, status=JobStatus.dead, attempts=3)
    asyncio.run(backend.enqueue(job))
    return job.id
