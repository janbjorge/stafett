"""Operator session, CSRF, and response hardening for the control plane.

Cookie signing is delegated to Starlette's ``SessionMiddleware`` (itsdangerous)
rather than hand-rolled: Stafett never invents crypto.
"""

from __future__ import annotations

import secrets
from collections.abc import Mapping, MutableMapping
from datetime import UTC, datetime, timedelta
from typing import Any

import orjson
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.gzip import GZipMiddleware
from starlette.requests import Request
from starlette.responses import Response
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from stafett.adapters.events import SSE_MEDIA_TYPE
from stafett.domain.jobs.models import utcnow

SESSION_OPERATOR_KEY = "operator"
SESSION_CSRF_KEY = "csrf"
# The tenant this session acts as. Written at login and never derived from a
# request parameter: it is the only thing separating one customer's jobs,
# tokens, and schedules from another's.
SESSION_TENANT_KEY = "tenant"
# Set for the operator-password login (ADR 0022), which is internal staff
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
# How often the idle claim is rewritten. Granularity, not policy.
SEEN_REFRESH_INTERVAL = timedelta(minutes=1)

# Responses under this prefix are Server-Sent Events and must not be compressed.
SSE_PATH_PREFIX = "/events/"

STATIC_CACHE_CONTROL = "public, max-age=31536000, immutable"

# Default for everything that is not a static file. Rendered HTML is
# session-dependent — a docs page swaps its whole shell once an operator logs in
# — and it embeds content-addressed asset URLs, so a copy kept across a deploy
# would go on requesting assets that have moved. Static responses set their own
# far-future policy and keep it, because an explicit header wins below.
DEFAULT_CACHE_CONTROL = "no-store"

# All executable code is served from this origin: htmx and the
# progressive-enhancement script are vendored. No 'unsafe-inline' anywhere.
#
# Google Fonts is the one third-party origin, and it is allowed for Inter only
# (ADR 0023). The stylesheet comes from fonts.googleapis.com and the font files
# from fonts.gstatic.com, so both need naming: style-src and font-src do not
# inherit from each other. Neither can execute script.
#
# 'inline-speculation-rules' permits the <script type="speculationrules"> block
# that prefetches job-detail pages. It allows that JSON block only; it does not
# permit any executable inline script.
#
# Note that style-src also governs style *attributes*, so templates cannot use
# inline styles either — dynamic sizing goes through CSS classes.
FONT_STYLE_ORIGIN = "https://fonts.googleapis.com"
FONT_FILE_ORIGIN = "https://fonts.gstatic.com"

CONTENT_SECURITY_POLICY = "; ".join(
    (
        "default-src 'self'",
        "base-uri 'self'",
        "form-action 'self'",
        "img-src 'self' data:",
        f"style-src 'self' {FONT_STYLE_ORIGIN}",
        f"font-src 'self' {FONT_FILE_ORIGIN}",
        "script-src 'self' 'inline-speculation-rules'",
        "connect-src 'self'",
        "object-src 'none'",
        "frame-ancestors 'none'",
    )
)

SECURITY_HEADERS = {
    "cache-control": DEFAULT_CACHE_CONTROL,
    "content-security-policy": CONTENT_SECURITY_POLICY,
    "x-content-type-options": "nosniff",
    "referrer-policy": "same-origin",
    "x-frame-options": "DENY",
    "cross-origin-opener-policy": "same-origin",
}


class SecurityHeadersMiddleware:
    """Attach hardening headers to every control-plane response."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                raw: list[tuple[bytes, bytes]] = message.setdefault("headers", [])
                # An explicit header from a route wins, so a response can opt
                # out of a default without editing this list.
                present = {name.lower() for name, _ in raw}
                for name, value in SECURITY_HEADERS.items():
                    if name.encode() not in present:
                        raw.append((name.encode(), value.encode()))
            await send(message)

        await self.app(scope, receive, send_with_headers)


# Whole-request byte clip (ADR 0011). The ADR placed this at the edge, but Fly
# Proxy has no body-size knob, so the app enforces it. Deliberately above the
# 1 MiB payload contract: a legitimate request also carries the URL, the
# headers map, and JSON framing. If MAX_PAYLOAD_BYTES changes, revisit this.
MAX_REQUEST_BYTES = 2 * 1024 * 1024

_TOO_LARGE_DETAIL = "request body exceeds the 2 MiB limit"
_TOO_LARGE_BODY = orjson.dumps({"detail": _TOO_LARGE_DETAIL})


class _BodyTooLarge(StarletteHTTPException):
    """Signal that a streamed request body crossed MAX_REQUEST_BYTES mid-read.

    An HTTPException subclass on purpose: FastAPI's body-reading block turns
    any other exception raised from ``receive`` into a generic 400 "error
    parsing the body", but re-raises HTTPException untouched, so this one
    reaches the exception handlers (or our backstop below) as a 413.
    """

    def __init__(self) -> None:
        super().__init__(status_code=413, detail=_TOO_LARGE_DETAIL)


class RequestSizeLimitMiddleware:
    """Reject request bodies over 2 MiB with 413 before a worker buffers them.

    A declared ``Content-Length`` over the cap is refused without reading the
    body at all. A chunked body — or one whose declared length lies — is
    counted as it streams and cut off at the same threshold, which matters
    because FastAPI buffers the whole body before any validator runs. The
    semantic 1 MiB payload contract stays in the enqueue schema (ADR 0011);
    this layer only shields the process.
    """

    def __init__(self, app: ASGIApp, *, max_bytes: int = MAX_REQUEST_BYTES) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        declared = _content_length(scope)
        if declared is not None and declared > self.max_bytes:
            await _send_too_large(send)
            return

        received = 0
        response_started = False

        async def counting_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    raise _BodyTooLarge()
            return message

        async def tracking_send(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, counting_receive, tracking_send)
        except _BodyTooLarge:
            # The app was still reading the body, so it cannot have responded.
            # If it somehow has, re-raise rather than corrupt the stream.
            if response_started:
                raise
            await _send_too_large(send)


def _content_length(scope: Scope) -> int | None:
    for name, value in scope.get("headers", ()):
        if name.lower() == b"content-length":
            try:
                return int(value)
            except ValueError:
                return None
    return None


async def _send_too_large(send: Send) -> None:
    await send(
        {
            "type": "http.response.start",
            "status": 413,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(_TOO_LARGE_BODY)).encode()),
            ],
        }
    )
    await send({"type": "http.response.body", "body": _TOO_LARGE_BODY})


class SseSafeGZipMiddleware:
    """Compress responses, but never an SSE stream.

    Starlette's ``GZipMiddleware`` compresses a streaming body without flushing
    per chunk, so an event-stream would sit in the compressor's buffer and the
    client would never see a live update. The decision has to be made before the
    response exists, so the response content-type is not available to key on —
    only the request is.

    Two request shapes are excluded. The dashboard stream lives under a known
    path prefix. ``GET /jobs/{id}`` has no dedicated path: it serves JSON or a
    stream depending on ``Accept``, and that header is the same thing the route
    itself negotiates on, so keying on it here cannot disagree with the route.
    """

    def __init__(self, app: ASGIApp, *, minimum_size: int = 500) -> None:
        self.app = app
        self.compressed = GZipMiddleware(app, minimum_size=minimum_size)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and not _streams_events(scope):
            await self.compressed(scope, receive, send)
            return
        await self.app(scope, receive, send)


def _streams_events(scope: Scope) -> bool:
    if str(scope.get("path", "")).startswith(SSE_PATH_PREFIX):
        return True
    for name, value in scope.get("headers", ()):
        if name.lower() != b"accept":
            continue
        offered = value.decode("latin-1")
        return any(
            part.split(";", 1)[0].strip() == SSE_MEDIA_TYPE
            for part in offered.split(",")
        )
    return False


class ImmutableStaticFiles(StaticFiles):
    """Serve content-addressed assets with a far-future immutable cache.

    Every asset URL carries a ``?v=<digest of the file>`` built by
    ``routes.static``, so editing an asset changes its URL and the stale entry
    can never be served again. That makes it safe to skip revalidation entirely
    rather than paying a 304 round-trip per asset per page load.
    """

    def file_response(self, *args: object, **kwargs: object) -> Response:
        response = super().file_response(*args, **kwargs)  # type: ignore[arg-type]
        response.headers["cache-control"] = STATIC_CACHE_CONTROL
        return response


def is_authenticated(request: Request) -> bool:
    return bool(request.session.get(SESSION_OPERATOR_KEY))


def log_in(
    request: Request,
    operator: str,
    *,
    tenant_id: str | None = None,
    staff: bool = False,
) -> None:
    now = utcnow()
    request.session[SESSION_OPERATOR_KEY] = operator
    request.session[SESSION_STAFF_KEY] = staff
    if tenant_id is None:
        request.session.pop(SESSION_TENANT_KEY, None)
    else:
        request.session[SESSION_TENANT_KEY] = tenant_id
    # When this session began, for the absolute ceiling and for revocation:
    # anything issued before an account signed out everywhere is dead.
    request.session[SESSION_ISSUED_AT_KEY] = int(now.timestamp())
    request.session[SESSION_SEEN_AT_KEY] = int(now.timestamp())
    # Rotate the CSRF token on privilege change so a token minted before login
    # cannot be replayed against the authenticated session.
    request.session[SESSION_CSRF_KEY] = secrets.token_urlsafe(32)


def session_issued_at(session: Mapping[str, Any]) -> datetime | None:
    return _claim(session, SESSION_ISSUED_AT_KEY)


def session_seen_at(session: Mapping[str, Any]) -> datetime | None:
    return _claim(session, SESSION_SEEN_AT_KEY)


def _claim(session: Mapping[str, Any], key: str) -> datetime | None:
    value = session.get(key)
    if not isinstance(value, int) or isinstance(value, bool):
        return None
    return datetime.fromtimestamp(value, tz=UTC)


def session_is_stale(session: Mapping[str, Any], *, now: datetime) -> bool:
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


def touch_session(session: MutableMapping[str, Any], *, now: datetime) -> None:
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
    value = request.session.get(SESSION_OPERATOR_KEY)
    return str(value) if value else "operator"


def session_tenant(request: Request) -> str | None:
    """The tenant this session logged in as, if it is a customer account.

    ``None`` for a staff password session, which has no account of its own.
    """
    value = request.session.get(SESSION_TENANT_KEY)
    return value if isinstance(value, str) and value else None


def is_staff(request: Request) -> bool:
    return bool(request.session.get(SESSION_STAFF_KEY))


# What a rate limiter counts against when it has no account to key on.
UNKNOWN_CLIENT = "unknown"


def client_ip(request: Request, *, trusted_header: str | None = None) -> str:
    """The caller's address, for rate limiting.

    ``X-Forwarded-For`` is **not** read unless a deployment names the header it
    trusts. Any client can send that header, so an unconditional read would let
    an attacker reset their own counter at will — the classic way a hand-rolled
    limiter turns into decoration. On Fly the trusted header is ``Fly-Client-IP``.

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


def csrf_token(request: Request) -> str:
    """Return this session's CSRF token, minting one on first use."""
    token = request.session.get(SESSION_CSRF_KEY)
    if not isinstance(token, str) or not token:
        token = secrets.token_urlsafe(32)
        request.session[SESSION_CSRF_KEY] = token
    return token


def csrf_valid(request: Request, submitted: str | None) -> bool:
    expected = request.session.get(SESSION_CSRF_KEY)
    if not isinstance(expected, str) or not expected or not submitted:
        return False
    return secrets.compare_digest(expected, submitted)


def no_store(response: Response) -> Response:
    """Mark a response uncacheable.

    ``SecurityHeadersMiddleware`` already defaults every non-static response to
    this, so calling it is belt and braces. It stays on the authenticated pages
    because there it is a requirement — a shared cache or the browser's back
    button must not resurface operator data after log-out — rather than the
    freshness convenience the default provides.
    """
    response.headers["cache-control"] = "no-store"
    return response
