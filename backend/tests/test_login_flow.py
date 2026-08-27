"""Passwordless login through the HTTP surface (ADR 0037).

The email provider is a ``MemoryEmailSender``, so these read the link out of
the captured message exactly as a person would read it out of their inbox.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from stafett.adapters.email.local import MemoryEmailSender
from stafett.adapters.persistence.accounts import (
    MemoryAccountRepository,
    MemoryLoginTokenRepository,
)
from stafett.adapters.queue import InMemoryBackend
from stafett.app import Services, build_services, create_api_app, create_control_app
from stafett.config import get_settings

BASE_URL = "https://stafett.test"
OPERATOR_PASSWORD = "operator-test-password"
SESSION_SECRET = "session-test-secret-with-enough-entropy"
ADDRESS = "person@example.com"


@pytest.fixture(autouse=True)
def _login_settings(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv(
        "STAFETT_DATABASE_URL", "postgresql://u:p@localhost:5432/stafett"
    )
    monkeypatch.setenv("STAFETT_SIGNING_SECRET", "whsec_test")
    monkeypatch.setenv("STAFETT_OPERATOR_PASSWORD", OPERATOR_PASSWORD)
    monkeypatch.setenv("STAFETT_SESSION_SECRET", SESSION_SECRET)
    monkeypatch.setenv("STAFETT_APP_BASE_URL", BASE_URL)
    # A sender is injected below, so nothing is written anywhere; this only
    # tells the config that email login is available.
    monkeypatch.setenv("STAFETT_EMAIL_LOG_LINKS", "true")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def email() -> MemoryEmailSender:
    return MemoryEmailSender()


def _client(email: MemoryEmailSender, **kwargs: object) -> TestClient:
    return _control(build_services(email=email, **kwargs))  # type: ignore[arg-type]


def _control(services: Services) -> TestClient:
    return TestClient(
        create_control_app(services, session_secret=SESSION_SECRET),
        # HTTPS: this module configures an https control-plane origin, so the
        # session cookie is Secure and a plain-http client would drop it.
        base_url="https://testserver",
        follow_redirects=False,
    )


def _api(services: Services) -> TestClient:
    """The API on its own origin, over the same services (ADR 0047)."""
    return TestClient(
        create_api_app(services), base_url="https://testserver", follow_redirects=False
    )


def _pair(email: MemoryEmailSender, **kwargs: object) -> tuple[TestClient, TestClient]:
    services = build_services(email=email, **kwargs)  # type: ignore[arg-type]
    return _control(services), _api(services)


def _csrf_from(html: str) -> str:
    match = re.search(r'name="csrf" value="([^"]+)"', html)
    assert match is not None, "no CSRF token rendered"
    return match.group(1)


def _request_link(
    client: TestClient, address: str = ADDRESS, next_url: str = "/"
) -> None:
    csrf = _csrf_from(client.get("/login").text)
    response = client.post(
        "/login", data={"email": address, "csrf": csrf, "next": next_url}
    )
    assert response.status_code == 200


def _link_path(email: MemoryEmailSender) -> str:
    """The verify URL from the newest message, as a path this client can GET."""
    message = email.last
    assert message is not None, "no email was sent"
    match = re.search(rf"{BASE_URL}(/login/verify\S+)", message.text)
    assert match is not None, f"no login link in:\n{message.text}"
    return match.group(1)


def _log_in(
    client: TestClient, email: MemoryEmailSender, address: str = ADDRESS
) -> str:
    _request_link(client, address)
    path = _link_path(email)
    response = client.get(path)
    assert response.status_code == 303, response.text
    return path


# ------------------------------------------------------------------ the form


def test_login_page_offers_the_email_form(email: MemoryEmailSender) -> None:
    body = _client(email).get("/login").text
    assert 'name="email"' in body
    # The staff password stays available alongside it (ADR 0022).
    assert 'name="password"' in body


def test_login_page_hides_the_email_form_without_a_provider(
    email: MemoryEmailSender, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("STAFETT_EMAIL_LOG_LINKS")
    get_settings.cache_clear()
    body = _client(email).get("/login").text
    assert 'name="email"' not in body
    assert 'name="password"' in body


# ------------------------------------------------------------- request a link


def test_requesting_a_link_sends_one_and_says_to_check_the_inbox(
    email: MemoryEmailSender,
) -> None:
    client = _client(email)
    _request_link(client)

    message = email.last
    assert message is not None
    assert message.to == ADDRESS
    assert f"{BASE_URL}/login/verify?token=stl_" in message.text


def test_the_link_carries_the_configured_origin_not_the_request_host(
    email: MemoryEmailSender,
) -> None:
    """A Host header is attacker-controlled and this URL carries a credential."""
    client = _client(email)
    csrf = _csrf_from(client.get("/login").text)
    client.post(
        "/login",
        data={"email": ADDRESS, "csrf": csrf},
        headers={"host": "evil.example.com"},
    )

    message = email.last
    assert message is not None
    assert "evil.example.com" not in message.text
    assert BASE_URL in message.text


def test_the_sent_page_looks_the_same_for_an_unknown_address(
    email: MemoryEmailSender,
) -> None:
    """Otherwise the page answers "does this address have an account?"."""
    client = _client(email)
    csrf = _csrf_from(client.get("/login").text)
    unknown = client.post("/login", data={"email": "nobody@example.com", "csrf": csrf})

    _log_in(client, email)
    client.post("/logout", data={"csrf": _csrf_from(client.get("/").text)})
    csrf = _csrf_from(client.get("/login").text)
    known = client.post("/login", data={"email": ADDRESS, "csrf": csrf})

    assert unknown.status_code == known.status_code == 200
    assert unknown.text.replace("nobody@example.com", ADDRESS) == known.text


def test_a_repeat_request_is_throttled_without_saying_so(
    email: MemoryEmailSender,
) -> None:
    client = _client(email)
    _request_link(client)
    first = email.last

    _request_link(client)

    # Same neutral page, and no second email.
    assert len(email.sent) == 1
    assert email.last is first


def test_a_malformed_address_is_reported_on_the_form(email: MemoryEmailSender) -> None:
    client = _client(email)
    csrf = _csrf_from(client.get("/login").text)
    response = client.post("/login", data={"email": "not-an-address", "csrf": csrf})

    assert response.status_code == 200
    assert "does not look like an email address" in response.text
    assert email.sent == ()


def test_submitting_nothing_asks_for_an_address(email: MemoryEmailSender) -> None:
    client = _client(email)
    csrf = _csrf_from(client.get("/login").text)
    response = client.post("/login", data={"csrf": csrf})

    assert "Enter your email address" in response.text
    assert email.sent == ()


def test_a_provider_failure_is_reported_rather_than_swallowed(
    email: MemoryEmailSender, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _client(email)
    csrf = _csrf_from(client.get("/login").text)

    async def refuse(message: object) -> None:
        from stafett.domain.email import EmailDeliveryError

        raise EmailDeliveryError("provider is down")

    monkeypatch.setattr(email, "send", refuse)
    response = client.post("/login", data={"email": ADDRESS, "csrf": csrf})

    assert response.status_code == 200
    assert "could not send that email" in response.text


def test_email_login_is_refused_when_no_provider_is_configured(
    email: MemoryEmailSender, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("STAFETT_EMAIL_LOG_LINKS")
    get_settings.cache_clear()
    client = _client(email)
    csrf = _csrf_from(client.get("/login").text)

    response = client.post("/login", data={"email": ADDRESS, "csrf": csrf})

    assert "Email login is not configured" in response.text
    assert email.sent == ()


# ----------------------------------------------------------------- redeem it


def test_redeeming_the_link_signs_the_account_in(email: MemoryEmailSender) -> None:
    client = _client(email)
    _request_link(client)

    response = client.get(_link_path(email))

    assert response.status_code == 303
    assert response.headers["location"] == "/"
    assert client.get("/").status_code == 200


def test_the_dashboard_greets_the_account_by_address(email: MemoryEmailSender) -> None:
    client = _client(email)
    _log_in(client, email)
    assert ADDRESS in client.get("/").text


def test_a_link_cannot_be_redeemed_twice(email: MemoryEmailSender) -> None:
    client = _client(email)
    path = _log_in(client, email)

    client.post("/logout", data={"csrf": _csrf_from(client.get("/").text)})
    response = client.get(path)

    assert response.status_code == 200
    assert "expired or was already used" in response.text
    assert client.get("/").status_code == 303


def test_a_forged_token_is_refused(email: MemoryEmailSender) -> None:
    client = _client(email)
    _request_link(client)

    response = client.get("/login/verify?token=stl_not-a-real-secret")

    assert response.status_code == 200
    assert "expired or was already used" in response.text
    assert client.get("/").status_code == 303


def test_the_next_target_cannot_become_an_open_redirect(
    email: MemoryEmailSender,
) -> None:
    client = _client(email)
    _request_link(client, next_url="https://evil.example.com/steal")

    link = _link_path(email)
    # The off-site target is dropped when the link is built, not merely when it
    # is followed, so a forwarded email cannot carry it either.
    assert parse_qs(urlparse(link).query)["next"] == ["/"]
    assert client.get(link).headers["location"] == "/"


# -------------------------------------------------------------- tenant scope


def test_a_new_account_sees_its_own_empty_dashboard(email: MemoryEmailSender) -> None:
    backend = InMemoryBackend()
    staff, staff_api = _pair(email, queue=backend)
    csrf = _csrf_from(staff.get("/login").text)
    staff.post("/login", data={"password": OPERATOR_PASSWORD, "csrf": csrf})
    staff_api.post("/enqueue", json={"url": "https://api.acme.dev/webhooks/ship"})
    assert "api.acme.dev/webhooks/ship" in staff.get("/").text

    customer = _client(email, queue=backend)
    _log_in(customer, email)

    # Same backend, different tenant: the staff session's job is not visible.
    assert "api.acme.dev/webhooks/ship" not in customer.get("/").text


def test_an_api_token_enqueues_into_the_account_that_created_it(
    email: MemoryEmailSender,
) -> None:
    """The dashboard and the API have to agree on which tenant a session is."""
    # Token enforcement on, as in every Postgres deployment: without it the API
    # resolves to the default tenant no matter what token is presented.
    client, api = _pair(email, require_api_token=True)
    _log_in(client, email, "one@example.com")
    token = _issue_api_token(client)

    response = api.post(
        "/enqueue",
        json={"url": "https://api.acme.dev/webhooks/one"},
        headers={"authorization": f"Bearer {token}"},
    )

    assert response.status_code == 202, response.text
    assert "api.acme.dev/webhooks/one" in client.get("/").text


def test_two_accounts_do_not_see_each_others_jobs(email: MemoryEmailSender) -> None:
    backend = InMemoryBackend()
    accounts = MemoryAccountRepository()
    logins = MemoryLoginTokenRepository()

    def customer() -> tuple[TestClient, TestClient]:
        return _pair(
            email,
            queue=backend,
            accounts=accounts,
            login_tokens=logins,
            require_api_token=True,
        )

    first, first_api = customer()
    _log_in(first, email, "one@example.com")
    first_api.post(
        "/enqueue",
        json={"url": "https://api.acme.dev/webhooks/one"},
        headers={"authorization": f"Bearer {_issue_api_token(first)}"},
    )
    assert "api.acme.dev/webhooks/one" in first.get("/").text

    second, _ = customer()
    _log_in(second, email, "two@example.com")

    # One queue, one account store, two tenants: neither sees the other.
    assert "api.acme.dev/webhooks/one" not in second.get("/").text
    assert "api.acme.dev/webhooks/one" in first.get("/").text


def _issue_api_token(client: TestClient) -> str:
    """Create an API token through the dashboard and return its one-time secret."""
    csrf = _csrf_from(client.get("/tokens").text)
    body = client.post("/tokens", data={"name": "test", "csrf": csrf}).text
    match = re.search(r"(stf_[A-Za-z0-9_\-]+)", body)
    assert match is not None, "the created secret was not rendered"
    return match.group(1)


# ------------------------------------------------------------- staff account


def test_the_operator_password_still_works(email: MemoryEmailSender) -> None:
    client = _client(email)
    csrf = _csrf_from(client.get("/login").text)

    response = client.post("/login", data={"password": OPERATOR_PASSWORD, "csrf": csrf})

    assert response.status_code == 303
    assert client.get("/").status_code == 200
