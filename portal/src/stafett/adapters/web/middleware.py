"""ASGI middleware and static-asset caching for the control plane.

Cookie signing is delegated to Starlette's ``SessionMiddleware`` (itsdangerous)
rather than hand-rolled: Stafett never invents crypto.
"""

from __future__ import annotations

import orjson
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import Response
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp, Message, Receive, Scope, Send

STATIC_CACHE_CONTROL = "public, max-age=31536000, immutable"

# Default for everything that is not a static file. Rendered HTML is
# session-dependent (a docs page swaps its whole shell once an operator logs in)
# and it embeds content-addressed asset URLs, so a copy kept across a deploy
# would go on requesting assets that have moved. Static responses set their own
# far-future policy and keep it, because an explicit header wins below.
DEFAULT_CACHE_CONTROL = "no-store"

# All executable code is served from this origin: htmx and the
# progressive-enhancement script are vendored. No 'unsafe-inline' anywhere.
#
# Google Fonts is the one third-party origin, and it is allowed for Inter only
# (ADR 0008). The stylesheet comes from fonts.googleapis.com and the font files
# from fonts.gstatic.com, so both need naming: style-src and font-src do not
# inherit from each other. Neither can execute script.
#
# Note that style-src also governs style *attributes*, so templates cannot use
# inline styles either: dynamic sizing goes through CSS classes.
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
        "script-src 'self'",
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


# Whole-request byte clip (ADR 0004). The ADR placed this at the edge, but Fly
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
    body at all. A chunked body, or one whose declared length lies, is
    counted as it streams and cut off at the same threshold, which matters
    because FastAPI buffers the whole body before any validator runs. This
    layer only shields the process.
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


def no_store(response: Response) -> Response:
    """Mark a response uncacheable.

    ``SecurityHeadersMiddleware`` already defaults every non-static response to
    this, so calling it is belt and braces. It stays on the authenticated pages
    because there it is a requirement (a shared cache or the browser's back
    button must not resurface operator data after log-out), rather than the
    freshness convenience the default provides.
    """
    response.headers["cache-control"] = "no-store"
    return response
