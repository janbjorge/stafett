"""Bad credentials never produce a session (ADR 0008, ADR 0008).

The positive flow is covered in `test_login_flow.py`. This file is the other
half: for every way a credential can be wrong — guessed, stale, replayed,
belonging to somebody else, or the stored digest of a real one — the answer is
the same page and no session.

"No session" is asserted by following up with a request to the dashboard root, because a
login page that renders an error while quietly setting a cookie would pass a
weaker assertion.
"""

from __future__ import annotations

import logging
import re
import uuid
from collections.abc import Iterator
from dataclasses import replace
from datetime import timedelta

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from stafett.adapters.email.local import MemoryEmailSender
from stafett.adapters.persistence.accounts import (
    MemoryAccountRepository,
    MemoryLoginTokenRepository,
)
from stafett.adapters.web import routes as web_routes
from stafett.domain.accounts import LOGIN_SECRET_PREFIX
from stafett.domain.auth import digest_secret
from stafett.domain.jobs.models import utcnow
from tests.dashboard import (
    OPERATOR_PASSWORD,
    client,
    csrf_from,
    link_path,
    login_settings,
    request_link,
)

ADDRESS = "person@example.com"
OTHER_ADDRESS = "someone-else@example.com"

# Rendered by verify_login for every failed redemption, whatever the cause.
REDEEM_FAILURE = "expired or was already used"


@pytest.fixture(autouse=True)
def _settings(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    yield from login_settings(monkeypatch)


@pytest.fixture
def email() -> MemoryEmailSender:
    return MemoryEmailSender()


@pytest.fixture
def logins() -> MemoryLoginTokenRepository:
    return MemoryLoginTokenRepository()


@pytest.fixture
def accounts() -> MemoryAccountRepository:
    return MemoryAccountRepository()


@pytest.fixture
def session(
    email: MemoryEmailSender,
    accounts: MemoryAccountRepository,
    logins: MemoryLoginTokenRepository,
) -> TestClient:
    return client(email=email, accounts=accounts, login_tokens=logins)


def _is_signed_in(session: TestClient) -> bool:
    """Whether this client can reach the control plane."""
    return session.get("/").status_code == 200


def _submit_password(session: TestClient, password: str) -> TestClient:
    csrf = csrf_from(session.get("/login").text)
    response = session.post("/login", data={"password": password, "csrf": csrf})
    assert response.status_code == 200, "a rejected password must not redirect"
    return session


# ---------------------------------------------------------------- password


def test_a_wrong_password_does_not_create_a_session(session: TestClient) -> None:
    _submit_password(session, "not-the-password")

    assert not _is_signed_in(session)


def test_an_empty_password_does_not_create_a_session(session: TestClient) -> None:
    csrf = csrf_from(session.get("/login").text)
    session.post("/login", data={"password": "", "csrf": csrf})

    assert not _is_signed_in(session)


def test_a_password_that_is_a_prefix_of_the_real_one_is_refused(
    session: TestClient,
) -> None:
    """compare_digest, not a prefix comparison."""
    _submit_password(session, OPERATOR_PASSWORD[:-1])

    assert not _is_signed_in(session)


def test_a_password_with_trailing_whitespace_is_refused(session: TestClient) -> None:
    _submit_password(session, OPERATOR_PASSWORD + " ")

    assert not _is_signed_in(session)


def test_the_password_path_is_closed_when_none_is_configured(
    monkeypatch: pytest.MonkeyPatch, session: TestClient
) -> None:
    from stafett.config import get_settings

    monkeypatch.delenv("STAFETT_OPERATOR_PASSWORD")
    get_settings.cache_clear()

    csrf = csrf_from(session.get("/login").text)
    response = session.post("/login", data={"password": "anything", "csrf": csrf})

    assert "control plane is disabled" in response.text
    assert not _is_signed_in(session)


def test_a_rejected_password_is_never_written_to_the_log(
    session: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    secret = "hunter2-please-do-not-log-me"

    with caplog.at_level(logging.DEBUG):
        _submit_password(session, secret)

    assert secret not in caplog.text


def test_a_rejected_password_is_not_reflected_into_the_page(
    session: TestClient,
) -> None:
    """A reflected credential lands in browser history and proxy logs."""
    secret = "hunter2-reflect-me"
    csrf = csrf_from(session.get("/login").text)

    response = session.post("/login", data={"password": secret, "csrf": csrf})

    assert secret not in response.text


# ------------------------------------------------------------- login links


def test_a_token_without_the_prefix_is_refused(session: TestClient) -> None:
    response = session.get("/login/verify", params={"token": "not-a-stafett-secret"})

    assert REDEEM_FAILURE in response.text
    assert not _is_signed_in(session)


def test_a_token_with_the_right_prefix_but_a_wrong_body_is_refused(
    session: TestClient, email: MemoryEmailSender
) -> None:
    request_link(session, ADDRESS)

    response = session.get(
        "/login/verify", params={"token": f"{LOGIN_SECRET_PREFIX}wrong-body"}
    )

    assert REDEEM_FAILURE in response.text
    assert not _is_signed_in(session)


def test_the_stored_digest_cannot_be_redeemed_as_the_secret(
    session: TestClient, email: MemoryEmailSender, logins: MemoryLoginTokenRepository
) -> None:
    """A leaked token table must yield nothing replayable."""
    request_link(session, ADDRESS)
    secret = _secret_from(link_path(email))
    stored = digest_secret(secret)

    for candidate in (stored.hex(), LOGIN_SECRET_PREFIX + stored.hex()):
        response = session.get("/login/verify", params={"token": candidate})
        assert REDEEM_FAILURE in response.text

    assert not _is_signed_in(session)


def test_an_expired_link_is_refused(
    session: TestClient, email: MemoryEmailSender, logins: MemoryLoginTokenRepository
) -> None:
    request_link(session, ADDRESS)
    path = link_path(email)
    _expire(logins, _secret_from(path))

    response = session.get(path)

    assert REDEEM_FAILURE in response.text
    assert not _is_signed_in(session)


def test_a_link_cannot_be_redeemed_a_second_time(
    session: TestClient,
    email: MemoryEmailSender,
    accounts: MemoryAccountRepository,
    logins: MemoryLoginTokenRepository,
) -> None:
    request_link(session, ADDRESS)
    path = link_path(email)
    assert session.get(path).status_code == 303

    # A different browser replaying the same link.
    other = client(email=email, accounts=accounts, login_tokens=logins)
    response = other.get(path)

    assert REDEEM_FAILURE in response.text
    assert not _is_signed_in(other)


def test_a_link_logs_in_the_address_it_was_issued_for_and_no_other(
    session: TestClient,
    email: MemoryEmailSender,
    accounts: MemoryAccountRepository,
    logins: MemoryLoginTokenRepository,
) -> None:
    request_link(session, ADDRESS)
    intended = link_path(email)

    victim = client(email=email, accounts=accounts, login_tokens=logins)
    request_link(victim, OTHER_ADDRESS)

    # The first link is redeemed by whoever has it — but it can only ever
    # produce the account it names.
    assert session.get(intended).status_code == 303
    assert ADDRESS in session.get("/").text
    assert OTHER_ADDRESS not in session.get("/").text


def test_the_verify_route_never_reflects_the_token_into_the_page(
    session: TestClient,
) -> None:
    token = f"{LOGIN_SECRET_PREFIX}reflect-me-into-the-html"

    response = session.get("/login/verify", params={"token": token})

    assert token not in response.text
    assert "reflect-me-into-the-html" not in response.text


def test_stafett_never_logs_a_presented_link_secret(
    session: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    """Nothing Stafett logs carries the secret.

    Scoped to our own loggers on purpose. A magic link puts the secret in a URL,
    so an HTTP access log — the test client's, a proxy's, uvicorn's — records it
    by construction. That is inherent to the mechanism and is why the token is
    single-use and short-lived (ADR 0008); what we control is that no Stafett
    log line adds another copy.
    """
    token = f"{LOGIN_SECRET_PREFIX}do-not-log-this-secret"

    with caplog.at_level(logging.DEBUG):
        session.get("/login/verify", params={"token": token})

    ours = [record for record in caplog.records if record.name.startswith("stafett")]
    assert all("do-not-log-this-secret" not in record.getMessage() for record in ours)


@pytest.mark.parametrize(
    "token",
    [
        "",
        "stl_",
        "not-a-secret",
        f"{LOGIN_SECRET_PREFIX}unknown",
        "stf_a-real-looking-api-token-but-the-wrong-kind",
    ],
    ids=["empty", "prefix-only", "no-prefix", "unknown", "api-token-shaped"],
)
def test_every_redeem_failure_renders_the_same_message(
    session: TestClient, token: str
) -> None:
    """One message for every cause: nothing here is an oracle."""
    response = session.get("/login/verify", params={"token": token})

    assert response.status_code == 200
    assert REDEEM_FAILURE in response.text
    assert not _is_signed_in(session)


# --------------------------------------------------- no cookie, no access


def _concrete(path: str) -> str:
    """Fill path parameters with a syntactically valid id."""
    return re.sub(r"\{[^}]+\}", str(uuid.uuid4()), path)


def _guarded_routes(method: str) -> list[APIRoute]:
    # /robots.txt is a constant that reads no session: a crawler is exactly the
    # caller it is for, and bouncing one to /login would tell it nothing.
    anonymous = {"/login", "/login/verify", "/logout", "/api-docs", "/robots.txt"}
    return [
        route
        for route in web_routes.router.routes
        if isinstance(route, APIRoute)
        and method in (route.methods or ())
        and route.path not in anonymous
    ]


@pytest.mark.parametrize(
    "path",
    [route.path for route in _guarded_routes("GET")],
)
def test_no_control_plane_page_is_readable_without_a_session(
    session: TestClient, path: str
) -> None:
    response = session.get(_concrete(path))

    assert response.status_code == 303
    assert response.headers["location"].startswith("/login?next=")


@pytest.mark.parametrize(
    "path",
    [route.path for route in _guarded_routes("POST")],
)
def test_no_control_plane_action_is_reachable_without_a_session(
    session: TestClient, path: str
) -> None:
    """Checked before CSRF, so an anonymous POST cannot even reach the token check."""
    response = session.post(_concrete(path), data={"csrf": "irrelevant"})

    assert response.status_code == 303
    assert response.headers["location"].startswith("/login?next=")


def test_the_route_lists_are_not_empty() -> None:
    """A collector that found nothing would make both parametrized tests vacuous."""
    assert len(_guarded_routes("GET")) >= 5
    assert len(_guarded_routes("POST")) >= 5


# ------------------------------------------------------------------ helpers


def _secret_from(path: str) -> str:
    match = re.search(r"token=([^&]+)", path)
    assert match is not None, f"no token in {path}"
    return match.group(1)


def _expire(logins: MemoryLoginTokenRepository, secret: str) -> None:
    """Age the stored token past its TTL, without moving the clock."""
    import asyncio

    token = asyncio.run(logins.find_by_digest(digest_secret(secret)))
    assert token is not None, "the link was never stored"
    asyncio.run(
        logins.insert(
            replace(
                token,
                created_at=token.created_at - timedelta(hours=1),
                expires_at=utcnow() - timedelta(seconds=1),
            )
        )
    )
