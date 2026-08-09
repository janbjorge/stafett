"""Guessing is bounded, and a legitimate login is not (ADR 0042).

Three budgets, all keyed on the client address: the operator password, link
requests, and link redemptions. Each test guesses until the budget is gone and
then asserts two things — that the guessing stops working, and that the guess
which *would* have worked also stops working. A limiter that lets the right
answer through during a lockout is a speed bump, not a limit.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from stafett.adapters.email.local import MemoryEmailSender
from stafett.adapters.persistence.accounts import (
    MemoryAccountRepository,
    MemoryLoginTokenRepository,
)
from stafett.adapters.persistence.auth_attempts import MemoryAuthAttempts
from stafett.adapters.web.security import UNKNOWN_CLIENT, client_ip
from stafett.config import get_settings
from stafett.domain.ratelimit import (
    AttemptScope,
    AuthThrottle,
    TooManyAttemptsError,
    default_limits,
    subject_digest,
)
from tests.dashboard import (
    FIRST_ADDRESS,
    OPERATOR_PASSWORD,
    client,
    csrf_from,
    link_path,
    login_settings,
)

PASSWORD_BUDGET = default_limits()[AttemptScope.password].max_attempts
LINK_BUDGET = default_limits()[AttemptScope.link_request].max_attempts
VERIFY_BUDGET = default_limits()[AttemptScope.link_verify].max_attempts

LOCKED_OUT = "Too many attempts"


@pytest.fixture(autouse=True)
def _settings(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    yield from login_settings(monkeypatch)


@pytest.fixture
def email() -> MemoryEmailSender:
    return MemoryEmailSender()


@pytest.fixture
def attempts() -> MemoryAuthAttempts:
    return MemoryAuthAttempts()


@pytest.fixture
def accounts() -> MemoryAccountRepository:
    return MemoryAccountRepository()


@pytest.fixture
def logins() -> MemoryLoginTokenRepository:
    return MemoryLoginTokenRepository()


@pytest.fixture
def session(
    email: MemoryEmailSender,
    attempts: MemoryAuthAttempts,
    accounts: MemoryAccountRepository,
    logins: MemoryLoginTokenRepository,
) -> TestClient:
    return client(
        email=email,
        auth_attempts=attempts,
        accounts=accounts,
        login_tokens=logins,
    )


def _guess_password(session: TestClient, password: str) -> str:
    csrf = csrf_from(session.get("/login").text)
    return session.post("/login", data={"password": password, "csrf": csrf}).text


def _request_link(session: TestClient, address: str) -> str:
    csrf = csrf_from(session.get("/login").text)
    return session.post("/login", data={"email": address, "csrf": csrf}).text


# ---------------------------------------------------------------- password


def test_repeated_wrong_passwords_are_locked_out(session: TestClient) -> None:
    for _ in range(PASSWORD_BUDGET):
        _guess_password(session, "wrong")

    assert LOCKED_OUT in _guess_password(session, "wrong")


def test_the_correct_password_is_refused_during_a_lockout(
    session: TestClient,
) -> None:
    """The whole point: burning the budget closes the door behind the attacker."""
    for _ in range(PASSWORD_BUDGET):
        _guess_password(session, "wrong")

    body = _guess_password(session, OPERATOR_PASSWORD)

    assert LOCKED_OUT in body
    assert session.get("/app").status_code == 303


def test_a_successful_login_clears_the_counter(session: TestClient) -> None:
    """Otherwise a slow typist would lock themselves out of their own dashboard."""
    for _ in range(PASSWORD_BUDGET - 1):
        _guess_password(session, "wrong")

    csrf = csrf_from(session.get("/login").text)
    assert (
        session.post(
            "/login", data={"password": OPERATOR_PASSWORD, "csrf": csrf}
        ).status_code
        == 303
    )

    csrf = csrf_from(session.get("/app").text)
    session.post("/logout", data={"csrf": csrf})
    for _ in range(PASSWORD_BUDGET - 1):
        _guess_password(session, "wrong")

    # Still inside budget, because the successful login reset it.
    assert LOCKED_OUT not in _guess_password(session, "wrong")


def test_the_lockout_message_says_nothing_about_the_password(
    session: TestClient,
) -> None:
    for _ in range(PASSWORD_BUDGET):
        _guess_password(session, "wrong")

    body = _guess_password(session, OPERATOR_PASSWORD)

    assert "Incorrect password" not in body


def test_the_password_lockout_is_per_client_address(
    attempts: MemoryAuthAttempts,
) -> None:
    """One attacker must not be able to lock out everybody else.

    Driven at the throttle rather than through TestClient, which has a single
    fixed socket address: the property is that the counter is keyed, and this
    is where the key is applied.
    """
    import asyncio

    throttle = AuthThrottle(attempts)

    async def scenario() -> bool:
        for _ in range(PASSWORD_BUDGET):
            await throttle.record_failure(AttemptScope.password, "203.0.113.4")
        with pytest.raises(TooManyAttemptsError):
            await throttle.guard(AttemptScope.password, "203.0.113.4")
        # A different address still has its full budget.
        await throttle.guard(AttemptScope.password, "198.51.100.7")
        return True

    assert asyncio.run(scenario())


# ------------------------------------------------------------ link requests


def test_link_requests_are_capped_across_many_addresses(
    session: TestClient, email: MemoryEmailSender
) -> None:
    """The per-address throttle does not bound a client cycling addresses."""
    for index in range(LINK_BUDGET):
        _request_link(session, f"victim{index}@example.com")
    assert len(email.sent) == LINK_BUDGET

    _request_link(session, "victim-over-budget@example.com")

    assert len(email.sent) == LINK_BUDGET


def test_a_capped_client_still_sees_the_neutral_page(
    session: TestClient, email: MemoryEmailSender
) -> None:
    """The cap must not become an oracle either."""
    for index in range(LINK_BUDGET):
        _request_link(session, f"victim{index}@example.com")

    body = _request_link(session, "victim-over-budget@example.com")

    assert "CHECK YOUR EMAIL" in body.upper()


def test_the_per_address_throttle_still_applies_inside_the_cap(
    session: TestClient, email: MemoryEmailSender
) -> None:
    _request_link(session, FIRST_ADDRESS)
    _request_link(session, FIRST_ADDRESS)

    # One mail, not two: the domain's one-a-minute rule is untouched.
    assert len(email.sent) == 1


# ------------------------------------------------------------ link redeem


def test_token_guessing_is_capped(session: TestClient) -> None:
    for index in range(VERIFY_BUDGET):
        session.get("/login/verify", params={"token": f"stl_guess{index}"})

    response = session.get("/login/verify", params={"token": "stl_guess-again"})

    assert LOCKED_OUT in response.text


def test_a_real_link_is_refused_during_a_verify_lockout(
    session: TestClient, email: MemoryEmailSender
) -> None:
    _request_link(session, FIRST_ADDRESS)
    genuine = link_path(email)
    for index in range(VERIFY_BUDGET):
        session.get("/login/verify", params={"token": f"stl_guess{index}"})

    response = session.get(genuine)

    assert LOCKED_OUT in response.text
    assert session.get("/app").status_code == 303


def test_a_successful_redemption_clears_the_verify_counter(
    session: TestClient, email: MemoryEmailSender
) -> None:
    for index in range(VERIFY_BUDGET - 1):
        session.get("/login/verify", params={"token": f"stl_guess{index}"})
    _request_link(session, FIRST_ADDRESS)

    assert session.get(link_path(email)).status_code == 303
    assert session.get("/app").status_code == 200


def test_guessing_does_not_consume_the_password_budget(
    session: TestClient,
) -> None:
    """Separate scopes, separate counters."""
    for index in range(VERIFY_BUDGET):
        session.get("/login/verify", params={"token": f"stl_guess{index}"})

    csrf = csrf_from(session.get("/login").text)
    response = session.post(
        "/login", data={"password": OPERATOR_PASSWORD, "csrf": csrf}
    )

    assert response.status_code == 303


# ----------------------------------------------------------- the subject


def test_the_subject_is_the_client_address_not_a_spoofable_header() -> None:
    """An unconditional X-Forwarded-For read is how limiters become decoration."""
    from starlette.requests import Request

    scope = {
        "type": "http",
        "headers": [(b"x-forwarded-for", b"198.51.100.7")],
        "client": ("203.0.113.4", 51234),
    }
    request = Request(scope)

    assert client_ip(request) == "203.0.113.4"
    assert client_ip(request, trusted_header="x-forwarded-for") == "198.51.100.7"


def test_a_request_without_an_address_counts_as_one_shared_subject() -> None:
    from starlette.requests import Request

    request = Request({"type": "http", "headers": []})

    assert client_ip(request) == UNKNOWN_CLIENT


def test_the_ledger_never_stores_the_subject_in_the_clear(
    attempts: MemoryAuthAttempts,
) -> None:
    """A rate limiter must not quietly become a visitor log."""
    import asyncio

    throttle = AuthThrottle(attempts)
    address = "203.0.113.4"

    asyncio.run(throttle.record_failure(AttemptScope.password, address))

    keys = list(attempts._attempts)  # noqa: SLF001 - asserting the storage shape
    assert keys == [(AttemptScope.password, subject_digest(address))]
    assert address not in repr(keys)


def test_the_throttle_fails_closed_when_its_store_is_unavailable(
    email: MemoryEmailSender,
) -> None:
    """A limiter that fails open is not a limiter."""

    class BrokenLedger(MemoryAuthAttempts):
        async def recent(self, *args: object, **kwargs: object) -> None:  # type: ignore[override]
            raise RuntimeError("database is unreachable")

    session = client(email=email, auth_attempts=BrokenLedger())
    csrf = csrf_from(session.get("/login").text)

    with pytest.raises(RuntimeError, match="unreachable"):
        session.post("/login", data={"password": OPERATOR_PASSWORD, "csrf": csrf})

    assert session.get("/app").status_code == 303


def test_the_configured_header_is_read_only_when_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("STAFETT_CLIENT_IP_HEADER", "Fly-Client-IP")
    get_settings.cache_clear()

    assert get_settings().client_ip_header == "Fly-Client-IP"


def test_the_retry_delay_covers_the_whole_window_when_nothing_is_recorded() -> None:
    """A budget of zero would otherwise report a nonsense retry-after."""
    import asyncio

    from stafett.domain.ratelimit import AttemptLimit, AttemptWindow

    class EmptyButFull(MemoryAuthAttempts):
        async def recent(self, *args: object, **kwargs: object) -> AttemptWindow:
            return AttemptWindow(count=1, oldest_at=None)

    throttle = AuthThrottle(
        EmptyButFull(),
        limits={AttemptScope.password: AttemptLimit(1, timedelta(minutes=5))},
    )

    async def scenario() -> int:
        try:
            await throttle.guard(AttemptScope.password, "203.0.113.4")
        except TooManyAttemptsError as exc:
            return exc.retry_after_seconds
        raise AssertionError("expected a lockout")

    assert asyncio.run(scenario()) == 300
