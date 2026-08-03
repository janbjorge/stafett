"""Operator session, CSRF, and response hardening for the control plane.

Cookie signing is delegated to Starlette's ``SessionMiddleware`` (itsdangerous)
rather than hand-rolled: Stafett never invents crypto.
"""

from __future__ import annotations

import secrets

from starlette.middleware.gzip import GZipMiddleware
from starlette.requests import Request
from starlette.responses import Response
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp, Message, Receive, Scope, Send

SESSION_OPERATOR_KEY = "operator"
SESSION_CSRF_KEY = "csrf"

# Responses under this prefix are Server-Sent Events and must not be compressed.
SSE_PATH_PREFIX = "/events/"

STATIC_CACHE_CONTROL = "public, max-age=31536000, immutable"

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


class SseSafeGZipMiddleware:
    """Compress responses, but never the SSE stream.

    Starlette's ``GZipMiddleware`` compresses a streaming body without flushing
    per chunk, so an event-stream would sit in the compressor's buffer and the
    dashboard would never see a live update. Excluding by path is reliable in a
    way that inspecting the response content-type is not, because the decision
    has to be made before the response exists.
    """

    def __init__(self, app: ASGIApp, *, minimum_size: int = 500) -> None:
        self.app = app
        self.compressed = GZipMiddleware(app, minimum_size=minimum_size)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and not str(scope.get("path", "")).startswith(
            SSE_PATH_PREFIX
        ):
            await self.compressed(scope, receive, send)
            return
        await self.app(scope, receive, send)


class ImmutableStaticFiles(StaticFiles):
    """Serve versioned assets with a far-future immutable cache.

    Every asset URL carries a ``?v=<version>`` built by ``routes.static``, so a
    deploy changes the URL and the old entry can never be served. That makes it
    safe to skip revalidation entirely rather than paying a 304 round-trip per
    asset per page load.
    """

    def file_response(self, *args: object, **kwargs: object) -> Response:
        response = super().file_response(*args, **kwargs)  # type: ignore[arg-type]
        response.headers["cache-control"] = STATIC_CACHE_CONTROL
        return response


def is_authenticated(request: Request) -> bool:
    return bool(request.session.get(SESSION_OPERATOR_KEY))


def log_in(request: Request, operator: str) -> None:
    request.session[SESSION_OPERATOR_KEY] = operator
    # Rotate the CSRF token on privilege change so a token minted before login
    # cannot be replayed against the authenticated session.
    request.session[SESSION_CSRF_KEY] = secrets.token_urlsafe(32)


def log_out(request: Request) -> None:
    request.session.clear()


def operator_name(request: Request) -> str:
    value = request.session.get(SESSION_OPERATOR_KEY)
    return str(value) if value else "operator"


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

    Applied to authenticated pages so a shared cache or the browser's back
    button cannot resurface operator data after log-out.
    """
    response.headers["cache-control"] = "no-store"
    return response
