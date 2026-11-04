"""Operator session state for the control plane."""

from __future__ import annotations

import secrets
from collections.abc import Mapping, MutableMapping
from datetime import UTC, datetime, timedelta

from starlette.requests import Request

from stafett.domain.clock import utcnow

SESSION_OPERATOR_KEY = "operator"
SESSION_CSRF_KEY = "csrf"
# The customer this session acts as. Written at login and never derived from a
# request parameter: it is the only thing separating one customer's
# account from another's.
SESSION_CUSTOMER_KEY = "customer"
# Set for the operator-password login (ADR 0008), which is internal staff
# access rather than a customer account.
SESSION_STAFF_KEY = "staff"
# When the session was created, and when it was last used. Both are epoch
# seconds so the signed cookie stays small and JSON-serialisable.
SESSION_ISSUED_AT_KEY = "iat"
SESSION_SEEN_AT_KEY = "seen"

# OWASP Session Management asks for both clocks. The dashboard can revoke API
# tokens and replay traffic, so an unattended browser is a real exposure; half
# an hour is the sheet's range for a low-risk application and this sits at the
# strict end of it.
IDLE_SESSION_TIMEOUT = timedelta(minutes=30)
# Matches the cookie's own max-age, so the two cannot disagree about when a
# session ends. Enforced server-side as well, because a cookie lifetime is a
# request the browser is free to ignore.
ABSOLUTE_SESSION_LIFETIME = timedelta(hours=12)
# How often the idle claim is rewritten. IDLE_SESSION_TIMEOUT is the policy;
# this only sets its resolution.
SEEN_REFRESH_INTERVAL = timedelta(minutes=1)

# What a rate limiter counts against when it has no account to key on.
UNKNOWN_CLIENT = "unknown"


def read_session(request: Request) -> Mapping[str, object]:
    """This request's session, or an empty one where there is no middleware.

    The public site runs without ``SessionMiddleware`` so it can never issue a
    cookie (ADR 0008), and ``request.session`` asserts rather than degrades.
    Reads go through here; writes still require the middleware, which is
    correct, because only the control plane writes.
    """
    session = request.scope.get("session")
    return session if isinstance(session, Mapping) else {}


def is_authenticated(request: Request) -> bool:
    return bool(read_session(request).get(SESSION_OPERATOR_KEY))


def log_in(
    request: Request,
    operator: str,
    *,
    customer_id: str | None = None,
    staff: bool = False,
) -> None:
    now = utcnow()
    request.session[SESSION_OPERATOR_KEY] = operator
    request.session[SESSION_STAFF_KEY] = staff
    if customer_id is None:
        request.session.pop(SESSION_CUSTOMER_KEY, None)
    else:
        request.session[SESSION_CUSTOMER_KEY] = customer_id
    # When this session began, for the absolute ceiling and for revocation:
    # anything issued before an account signed out everywhere is dead.
    request.session[SESSION_ISSUED_AT_KEY] = int(now.timestamp())
    request.session[SESSION_SEEN_AT_KEY] = int(now.timestamp())
    # Rotate the CSRF token on privilege change so a token minted before login
    # cannot be replayed against the authenticated session.
    request.session[SESSION_CSRF_KEY] = secrets.token_urlsafe(32)


def session_issued_at(session: Mapping[str, object]) -> datetime | None:
    return _claim(session, SESSION_ISSUED_AT_KEY)


def session_seen_at(session: Mapping[str, object]) -> datetime | None:
    return _claim(session, SESSION_SEEN_AT_KEY)


def _claim(session: Mapping[str, object], key: str) -> datetime | None:
    value = session.get(key)
    if not isinstance(value, int) or isinstance(value, bool):
        return None
    return datetime.fromtimestamp(value, tz=UTC)


def session_is_stale(session: Mapping[str, object], *, now: datetime) -> bool:
    """Whether this session has aged out, by either clock.

    A session with no ``iat`` claim is stale by definition: it was minted before
    this rule existed, or by something that did not go through ``log_in``.
    Neither is a session we can reason about, so it does not get to continue.
    """
    if not session.get(SESSION_OPERATOR_KEY):
        return False

    issued_at = session_issued_at(session)
    if issued_at is None or now - issued_at >= ABSOLUTE_SESSION_LIFETIME:
        return True

    seen_at = session_seen_at(session) or issued_at
    return now - seen_at >= IDLE_SESSION_TIMEOUT


def touch_session(session: MutableMapping[str, object], *, now: datetime) -> None:
    """Push the idle deadline out, at most once per refresh interval.

    Rewriting the claim on every request would re-issue the cookie on every
    request for no gain; a minute of granularity is far finer than the timeout
    it feeds.
    """
    if not session.get(SESSION_OPERATOR_KEY):
        return
    seen_at = session_seen_at(session)
    if seen_at is not None and now - seen_at < SEEN_REFRESH_INTERVAL:
        return
    session[SESSION_SEEN_AT_KEY] = int(now.timestamp())


def log_out(request: Request) -> None:
    request.session.clear()


def operator_name(request: Request) -> str:
    value = read_session(request).get(SESSION_OPERATOR_KEY)
    return str(value) if value else "operator"


def session_customer(request: Request) -> str | None:
    """The customer this session logged in as, if it is a customer account.

    ``None`` for a staff password session, which has no account of its own.
    """
    value = read_session(request).get(SESSION_CUSTOMER_KEY)
    return value if isinstance(value, str) and value else None


def is_staff(request: Request) -> bool:
    return bool(read_session(request).get(SESSION_STAFF_KEY))


def client_ip(request: Request, *, trusted_header: str | None = None) -> str:
    """The caller's address, for rate limiting.

    ``X-Forwarded-For`` is read only when a deployment names the header it
    trusts. Any client can send that header, so an unconditional read would let
    an attacker reset their own counter at will and the limiter would stop
    nothing. On Fly the trusted header is ``Fly-Client-IP``.

    A request with no address at all (ASGI allows it) counts as one shared
    subject rather than as unlimited.
    """
    if trusted_header:
        forwarded = request.headers.get(trusted_header)
        if forwarded:
            # A comma-separated chain is the proxy's own history; the first hop
            # is the one it observed.
            return forwarded.split(",")[0].strip()
    return request.client.host if request.client else UNKNOWN_CLIENT
