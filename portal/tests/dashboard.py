"""Helpers for driving the control plane in tests.

A plain module rather than a ``conftest.py`` fixture set: a scoped test run
should import what it uses, not inherit it.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from stafett.adapters.email.local import MemoryEmailSender
from stafett.app import Services, build_services, create_control_app
from stafett.config import get_settings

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
    """A control-plane client. Its routes sit at the root (ADR 0008)."""
    return control_client(build_services(**kwargs))  # type: ignore[arg-type]


def control_client(services: Services) -> TestClient:
    return TestClient(
        create_control_app(services, session_secret=SESSION_SECRET),
        base_url=CLIENT_ORIGIN,
        follow_redirects=False,
    )


def csrf_from(html: str) -> str:
    match = re.search(r'name="csrf" value="([^"]+)"', html)
    assert match is not None, "no CSRF token rendered"
    return match.group(1)


def log_in_with_password(session: TestClient) -> TestClient:
    """Staff login (ADR 0008). Acts as the default customer."""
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
