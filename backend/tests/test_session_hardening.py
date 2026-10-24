"""Cookie policy, session lifetime, and logout that actually ends a session.

A signed cookie is only as good as the rules applied when it comes back. Three
properties are asserted here, each of which OWASP Session Management asks for
and none of which a signed cookie gives you for free:

* the cookie is `Secure`, `HttpOnly`, `SameSite=Lax`, and `__Host-` prefixed
  wherever TLS is in play;
* a session dies of idleness and of old age, on the server's clock;
* logging out kills the session everywhere, not just in the browser that asked.

The last one is tested by replaying a captured cookie against a *second* app
instance, because "logged out" has to mean something across gunicorn workers,
not just inside the process that handled the POST.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from stafett.adapters.email.local import MemoryEmailSender
from stafett.adapters.persistence.accounts import (
    MemoryAccountRepository,
    MemoryLoginTokenRepository,
)
from stafett.adapters.persistence.auth_attempts import MemoryAuthAttempts
from stafett.adapters.web.session import (
    ABSOLUTE_SESSION_LIFETIME,
    IDLE_SESSION_TIMEOUT,
    SESSION_ISSUED_AT_KEY,
    SESSION_OPERATOR_KEY,
    SESSION_SEEN_AT_KEY,
    session_is_stale,
)
from stafett.app import (
    SECURE_SESSION_COOKIE,
    SESSION_COOKIE,
    SESSION_MAX_AGE_SECONDS,
    build_services,
    create_api_app,
    create_control_app,
    create_site_app,
    session_cookie_policy,
)
from stafett.config import get_settings
from stafett.domain.jobs.models import utcnow
from tests.dashboard import (
    CLIENT_ORIGIN,
    FIRST_ADDRESS,
    SESSION_SECRET,
    client,
    csrf_from,
    issue_api_token,
    log_in_as,
    log_in_with_password,
    login_settings,
    request_link,
)


@pytest.fixture(autouse=True)
def _settings(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    yield from login_settings(monkeypatch)


@pytest.fixture
def email() -> MemoryEmailSender:
    return MemoryEmailSender()


@pytest.fixture
def accounts() -> MemoryAccountRepository:
    return MemoryAccountRepository()


@pytest.fixture
def logins() -> MemoryLoginTokenRepository:
    return MemoryLoginTokenRepository()


def _customer(
    email: MemoryEmailSender,
    accounts: MemoryAccountRepository,
    logins: MemoryLoginTokenRepository,
) -> TestClient:
    session = client(email=email, accounts=accounts, login_tokens=logins)
    log_in_as(session, email, FIRST_ADDRESS)
    return session


def _cookie_header(response: object) -> str:
    """The Set-Cookie header, lower-cased: Starlette writes its attributes so."""
    headers = getattr(response, "headers", None)
    assert headers is not None
    return str(headers.get("set-cookie", ""))


# ------------------------------------------------------- cookie attributes


def test_the_session_cookie_is_secure_httponly_and_lax_over_https(
    email: MemoryEmailSender,
    accounts: MemoryAccountRepository,
    logins: MemoryLoginTokenRepository,
) -> None:
    session = client(email=email, accounts=accounts, login_tokens=logins)

    header = _cookie_header(session.get("/login")).lower()

    assert "httponly" in header
    assert "secure" in header
    # Lax, not Strict: a login link arrives from a mail client, and Strict would
    # drop the cookie on that navigation (ADR 0008).
    assert "samesite=lax" in header
    assert f"max-age={SESSION_MAX_AGE_SECONDS}" in header


def test_the_session_cookie_takes_the_host_prefix_when_it_is_secure(
    email: MemoryEmailSender,
    accounts: MemoryAccountRepository,
    logins: MemoryLoginTokenRepository,
) -> None:
    """__Host- is a browser-enforced contract: Secure, Path=/, no Domain."""
    session = client(email=email, accounts=accounts, login_tokens=logins)

    header = _cookie_header(session.get("/login"))

    assert header.startswith(SECURE_SESSION_COOKIE)
    assert "path=/" in header.lower()
    assert "domain=" not in header.lower()


def test_the_cookie_is_not_secure_without_an_https_origin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A Secure cookie on a plain-http laptop is never sent back at all."""
    monkeypatch.setenv("STAFETT_APP_BASE_URL", "http://localhost:8000")
    get_settings.cache_clear()

    name, secure = session_cookie_policy()

    assert (name, secure) == (SESSION_COOKIE, False)


def test_the_cookie_flag_can_be_forced_for_a_proxy_that_terminates_tls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("STAFETT_APP_BASE_URL", "http://localhost:8000")
    monkeypatch.setenv("STAFETT_SESSION_COOKIE_SECURE", "true")
    get_settings.cache_clear()

    assert session_cookie_policy() == (SECURE_SESSION_COOKIE, True)


def test_only_the_control_plane_issues_a_cookie() -> None:
    """The other two origins carry no session middleware at all (ADR 0008).

    Nothing to keep in step, and nothing for a sibling origin to overwrite:
    stafett.dev and api.stafett.dev never send Set-Cookie.
    """
    site = TestClient(create_site_app(), base_url="https://testserver")
    api = TestClient(create_api_app(), base_url="https://testserver")
    control = client()

    assert _cookie_header(site.get("/")) == ""
    assert _cookie_header(api.get("/api-docs")) == ""
    assert _cookie_header(control.get("/login")).startswith(session_cookie_policy()[0])


# ---------------------------------------------------------------- lifetime


def test_a_fresh_session_is_not_stale() -> None:
    now = utcnow()
    session = {
        SESSION_OPERATOR_KEY: "person@example.com",
        SESSION_ISSUED_AT_KEY: int(now.timestamp()),
        SESSION_SEEN_AT_KEY: int(now.timestamp()),
    }

    assert not session_is_stale(session, now=now)


def test_a_session_idle_past_the_timeout_is_stale() -> None:
    issued = utcnow()
    session = {
        SESSION_OPERATOR_KEY: "person@example.com",
        SESSION_ISSUED_AT_KEY: int(issued.timestamp()),
        SESSION_SEEN_AT_KEY: int(issued.timestamp()),
    }

    assert session_is_stale(session, now=issued + IDLE_SESSION_TIMEOUT)


def test_activity_extends_the_idle_window_but_not_the_absolute_one() -> None:
    issued = utcnow()
    active = issued + ABSOLUTE_SESSION_LIFETIME
    session = {
        SESSION_OPERATOR_KEY: "person@example.com",
        SESSION_ISSUED_AT_KEY: int(issued.timestamp()),
        # Used one second ago: not idle by any measure.
        SESSION_SEEN_AT_KEY: int((active).timestamp()),
    }

    assert session_is_stale(session, now=active)


def test_a_session_without_an_issued_at_claim_is_stale() -> None:
    """Anything that did not come through log_in cannot be reasoned about."""
    session = {SESSION_OPERATOR_KEY: "person@example.com"}

    assert session_is_stale(session, now=utcnow())


def test_an_anonymous_session_is_never_stale() -> None:
    """A cookie holding only a CSRF token must not be churned on every request."""
    assert not session_is_stale({"csrf": "token"}, now=utcnow())


def test_an_idle_session_is_refused_by_the_dashboard(
    email: MemoryEmailSender,
    accounts: MemoryAccountRepository,
    logins: MemoryLoginTokenRepository,
) -> None:
    session = _customer(email, accounts, logins)
    assert session.get("/").status_code == 200

    _age_session(session, IDLE_SESSION_TIMEOUT.total_seconds() + 60)

    assert session.get("/").status_code == 303


def test_a_session_past_its_absolute_lifetime_is_refused(
    email: MemoryEmailSender,
    accounts: MemoryAccountRepository,
    logins: MemoryLoginTokenRepository,
) -> None:
    """Even a session used every minute ends after twelve hours."""
    session = _customer(email, accounts, logins)

    _age_session(
        session,
        ABSOLUTE_SESSION_LIFETIME.total_seconds() + 60,
        keep_seen_fresh=True,
    )

    assert session.get("/").status_code == 303


def test_the_staff_session_expires_on_the_same_clocks(
    email: MemoryEmailSender,
) -> None:
    session = log_in_with_password(client(email=email))
    assert session.get("/").status_code == 200

    _age_session(session, IDLE_SESSION_TIMEOUT.total_seconds() + 60)

    assert session.get("/").status_code == 303


# -------------------------------------------------------------- revocation


def test_logging_out_kills_a_cookie_copied_to_another_client(
    email: MemoryEmailSender,
    accounts: MemoryAccountRepository,
    logins: MemoryLoginTokenRepository,
) -> None:
    """The property a signed cookie does not give you for free."""
    session = _customer(email, accounts, logins)
    stolen = dict(session.cookies)

    thief = client(email=email, accounts=accounts, login_tokens=logins)
    thief.cookies.update(stolen)
    assert thief.get("/").status_code == 200, "the copy has to work first"

    csrf = csrf_from(session.get("/").text)
    assert session.post("/logout", data={"csrf": csrf}).status_code == 303

    # Same cookie, different process, after the owner signed out.
    thief.cookies.update(stolen)
    assert thief.get("/").status_code == 303


def test_logging_out_does_not_touch_another_account(
    email: MemoryEmailSender,
    accounts: MemoryAccountRepository,
    logins: MemoryLoginTokenRepository,
) -> None:
    one = _customer(email, accounts, logins)
    two = client(email=email, accounts=accounts, login_tokens=logins)
    log_in_as(two, email, "other@example.com")

    csrf = csrf_from(one.get("/").text)
    one.post("/logout", data={"csrf": csrf})

    assert two.get("/").status_code == 200


def test_a_session_minted_in_the_same_second_as_the_sign_out_is_refused(
    accounts: MemoryAccountRepository,
) -> None:
    """`iat` has one-second resolution, so the comparison has to be inclusive."""
    import asyncio

    from stafett.domain.accounts import AccountService

    service = AccountService(accounts=accounts, logins=MemoryLoginTokenRepository())

    async def scenario() -> bool:
        issued = await service.request_login(FIRST_ADDRESS)  # type: ignore[arg-type]
        account = await service.redeem(issued.secret)
        assert account is not None
        await service.sign_out_everywhere(account.tenant_id)
        cutoff = await accounts.sessions_valid_from(account.tenant_id)
        assert cutoff is not None
        return await service.session_is_current(account.tenant_id, cutoff)

    assert asyncio.run(scenario()) is False


def test_the_staff_session_survives_a_customer_sign_out(
    email: MemoryEmailSender,
    accounts: MemoryAccountRepository,
    logins: MemoryLoginTokenRepository,
) -> None:
    """Staff access has no account behind it, so there is nothing to revoke."""
    customer = _customer(email, accounts, logins)
    staff = log_in_with_password(
        client(email=email, accounts=accounts, login_tokens=logins)
    )

    csrf = csrf_from(customer.get("/").text)
    customer.post("/logout", data={"csrf": csrf})

    assert staff.get("/").status_code == 200


def test_a_cookie_signed_with_another_secret_is_refused(
    email: MemoryEmailSender,
    accounts: MemoryAccountRepository,
    logins: MemoryLoginTokenRepository,
) -> None:
    session = _customer(email, accounts, logins)
    stolen = dict(session.cookies)

    other_app = TestClient(
        create_control_app(
            build_services(email=email, accounts=accounts, login_tokens=logins),
            session_secret="a-different-signing-secret-entirely",
        ),
        base_url="https://testserver",
        follow_redirects=False,
    )
    other_app.cookies.update(stolen)

    assert other_app.get("/").status_code == 303


def test_a_tampered_cookie_is_refused(
    email: MemoryEmailSender,
    accounts: MemoryAccountRepository,
    logins: MemoryLoginTokenRepository,
) -> None:
    session = _customer(email, accounts, logins)
    name, value = next(iter(session.cookies.items()))

    session.cookies.set(name, value[:-4] + "AAAA")

    assert session.get("/").status_code == 303


# -------------------------------------------------------------- delete account


def test_deleting_needs_the_account_email_typed_back(
    email: MemoryEmailSender,
    accounts: MemoryAccountRepository,
    logins: MemoryLoginTokenRepository,
) -> None:
    session = _customer(email, accounts, logins)
    csrf = csrf_from(session.get("/profile").text)

    response = session.post(
        "/profile/delete",
        data={"confirm_email": "not-my-address@example.com", "csrf": csrf},
    )

    assert response.status_code == 200
    assert "did not match" in response.text
    # Nothing happened: the session is still good.
    assert session.get("/").status_code == 200


def test_deleting_signs_out_revokes_tokens_and_blocks_relogin(
    email: MemoryEmailSender,
    accounts: MemoryAccountRepository,
    logins: MemoryLoginTokenRepository,
) -> None:
    import asyncio

    services = build_services(email=email, accounts=accounts, login_tokens=logins)
    app = create_control_app(services, session_secret=SESSION_SECRET)
    session = TestClient(app, base_url=CLIENT_ORIGIN, follow_redirects=False)
    log_in_as(session, email, FIRST_ADDRESS)
    token = issue_api_token(session)
    csrf = csrf_from(session.get("/profile").text)

    response = session.post(
        "/profile/delete",
        data={"confirm_email": FIRST_ADDRESS, "csrf": csrf},
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/login"

    # Signed out, on the same request's own cookie.
    assert session.get("/").status_code == 303

    # The API token stopped working: revoked, not just orphaned.
    assert asyncio.run(services.api_tokens.authenticate(token)) is None

    # Trying to come back in gets the same neutral page and no new mail: the
    # email is locked out, and that fact is not observable from outside.
    sent_before = len(email.sent)
    other = client(email=email, accounts=accounts, login_tokens=logins)
    request_link(other, FIRST_ADDRESS)
    assert len(email.sent) == sent_before


def test_a_deleted_tenants_billing_history_survives_the_delete(
    email: MemoryEmailSender,
    accounts: MemoryAccountRepository,
    logins: MemoryLoginTokenRepository,
) -> None:
    """The abuse case: delete-then-recreate must not reset the free allowance.

    It cannot, because sign-up for that address is blocked outright for 30
    days rather than the tenant_id (and its billing counters) being freed up
    for reuse.
    """
    import asyncio

    from stafett.domain.email import EmailAddress

    session = _customer(email, accounts, logins)
    account_before = asyncio.run(accounts.find_by_email(EmailAddress(FIRST_ADDRESS)))
    assert account_before is not None

    csrf = csrf_from(session.get("/profile").text)
    session.post(
        "/profile/delete",
        data={"confirm_email": FIRST_ADDRESS, "csrf": csrf},
    )

    account_after = asyncio.run(accounts.find_by_email(EmailAddress(FIRST_ADDRESS)))
    assert account_after is not None
    assert account_after.tenant_id == account_before.tenant_id
    assert account_after.deleted_at is not None


def test_a_staff_session_cannot_delete_an_account_it_does_not_have(
    email: MemoryEmailSender,
) -> None:
    staff = log_in_with_password(client(email=email))
    csrf = csrf_from(staff.get("/profile").text)

    response = staff.post(
        "/profile/delete",
        data={"confirm_email": "operator", "csrf": csrf},
    )

    assert response.status_code == 400
    assert staff.get("/").status_code == 200


# ------------------------------------------------------------------ wiring


def test_the_control_plane_installs_the_freshness_middleware() -> None:
    """A missing middleware would silently restore the old, unbounded session."""
    installed = {
        getattr(middleware.cls, "__name__", "")
        for middleware in create_control_app().user_middleware
    }
    assert "SessionFreshnessMiddleware" in installed


def test_the_other_origins_carry_no_session_middleware_to_guard() -> None:
    """Nothing to expire where nothing is ever issued (ADR 0008)."""
    for app in (create_site_app(), create_api_app()):
        installed = {
            getattr(middleware.cls, "__name__", "")
            for middleware in app.user_middleware
        }
        assert "SessionMiddleware" not in installed
        assert "SessionFreshnessMiddleware" not in installed


def test_the_public_site_registers_no_startup_work() -> None:
    """The host router hands lifespan to the control plane alone.

    If the site ever grew startup state, that state would silently never be
    entered on the web service.
    """
    site = create_site_app()
    assert site.router.on_startup == []
    assert site.router.on_shutdown == []


# ------------------------------------------------------------------ helpers


def _age_session(
    session: TestClient, seconds: float, *, keep_seen_fresh: bool = False
) -> None:
    """Rewrite the client's cookie so its claims look ``seconds`` old.

    The claims are re-signed with the app's own serializer, so this exercises
    the freshness check rather than the signature check — an unsigned forgery
    would be rejected for the wrong reason.
    """
    import json
    from base64 import b64decode, b64encode

    from itsdangerous import TimestampSigner

    name, value = next(iter(session.cookies.items()))
    signer = TimestampSigner(SESSION_SECRET)
    data = json.loads(b64decode(signer.unsign(value, max_age=SESSION_MAX_AGE_SECONDS)))

    now = int(utcnow().timestamp())
    data[SESSION_ISSUED_AT_KEY] = now - int(seconds)
    data[SESSION_SEEN_AT_KEY] = now if keep_seen_fresh else now - int(seconds)

    session.cookies.set(
        name, signer.sign(b64encode(json.dumps(data).encode())).decode()
    )


def test_the_age_helper_matches_starlettes_cookie_format(
    email: MemoryEmailSender,
    accounts: MemoryAccountRepository,
    logins: MemoryLoginTokenRepository,
) -> None:
    """If the helper wrote an unreadable cookie, every ageing test would pass."""
    session = _customer(email, accounts, logins)

    _age_session(session, 1)

    assert session.get("/").status_code == 200
    assert re.match(r"^__Host-", next(iter(session.cookies)))


# ------------------------------------------------- the guard's own edges


def test_the_guard_ignores_a_scope_with_no_session() -> None:
    """Websocket and lifespan scopes have no session to judge."""
    import asyncio

    from stafett.adapters.web.session_guard import SessionFreshnessMiddleware

    seen: list[str] = []

    async def app(scope: dict[str, object], receive: object, send: object) -> None:
        seen.append(str(scope["type"]))

    middleware = SessionFreshnessMiddleware(app)  # type: ignore[arg-type]
    asyncio.run(middleware({"type": "websocket"}, _noop, _noop))  # type: ignore[arg-type]
    asyncio.run(middleware({"type": "http"}, _noop, _noop))  # type: ignore[arg-type]

    assert seen == ["websocket", "http"]


def test_a_revocation_lookup_that_raises_ends_the_session() -> None:
    """Fail closed: an unreachable store must not extend a stolen cookie."""
    import asyncio

    from stafett.adapters.web.deps import LoginServices
    from stafett.adapters.web.session import SESSION_TENANT_KEY
    from stafett.adapters.web.session_guard import SessionFreshnessMiddleware
    from stafett.domain.ratelimit import AuthThrottle

    class ExplodingAccounts:
        async def session_is_current(self, *args: object) -> bool:
            raise RuntimeError("database is unreachable")

    class State:
        login_services = LoginServices(
            accounts=ExplodingAccounts(),  # type: ignore[arg-type]
            email=MemoryEmailSender(),
            throttle=AuthThrottle(MemoryAuthAttempts()),
        )

    class App:
        state = State()

    now = int(utcnow().timestamp())
    session = {
        SESSION_OPERATOR_KEY: "person@example.com",
        SESSION_TENANT_KEY: "ten_000000000001",
        SESSION_ISSUED_AT_KEY: now,
        SESSION_SEEN_AT_KEY: now,
    }
    scope = {"type": "http", "session": session, "app": App(), "path": "/"}

    async def app(scope: dict[str, object], receive: object, send: object) -> None:
        return None

    asyncio.run(SessionFreshnessMiddleware(app)(scope, _noop, _noop))  # type: ignore[arg-type]

    assert session == {}


async def _noop() -> None:
    return None


def test_the_guard_is_inert_when_login_services_are_missing() -> None:
    """An app assembled without login wiring must still serve, not 500."""
    import asyncio

    from stafett.adapters.web.session import SESSION_TENANT_KEY
    from stafett.adapters.web.session_guard import SessionFreshnessMiddleware

    class App:
        class state:  # noqa: N801 - mirrors Starlette's attribute holder
            pass

    now = int(utcnow().timestamp())
    session = {
        SESSION_OPERATOR_KEY: "person@example.com",
        SESSION_TENANT_KEY: "ten_000000000001",
        SESSION_ISSUED_AT_KEY: now,
        SESSION_SEEN_AT_KEY: now,
    }
    scope = {"type": "http", "session": session, "app": App(), "path": "/"}
    served: list[bool] = []

    async def app(scope: dict[str, object], receive: object, send: object) -> None:
        served.append(True)

    asyncio.run(SessionFreshnessMiddleware(app)(scope, _noop, _noop))  # type: ignore[arg-type]

    assert served == [True]
    assert session[SESSION_OPERATOR_KEY] == "person@example.com"
