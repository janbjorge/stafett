"""Serve several ASGI apps from one process, picked by the request's host.

Stafett answers on three origins (ADR 0008): the public site, the control
plane, and the job API. They are separate apps because they share no session
and almost no surface, but a preview deployment runs all of them on one
Machine, and the web service runs two of them on every Machine. This is the
piece that decides which one a request belongs to.

The host header selects between apps we already built. It never becomes part of
a URL, a redirect, or a link, so the "never trust Host" property the login flow
depends on (``routes/auth.py``) is untouched.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from starlette.types import ASGIApp, Receive, Scope, Send


def normalize_host(value: str) -> str:
    """Lowercase a Host header and drop its port.

    Bracketed IPv6 literals keep their brackets, so ``[::1]:8000`` and ``[::1]``
    resolve to the same key.
    """
    host = value.strip().lower()
    if host.startswith("["):
        end = host.find("]")
        return host[: end + 1] if end != -1 else host
    return host.partition(":")[0]


@dataclass(frozen=True, slots=True)
class HostRouter:
    """Dispatch by host, with one child owning the lifespan.

    ``lifespan`` goes to ``primary`` alone. Only one child holds startup state
    — the connection pool and the LISTEN broker — and the others register no
    startup handlers, so multiplexing the protocol across all of them would buy
    nothing and cost a second failure mode during boot. ``create_site_app``
    keeps that true; ``tests/test_hosts.py`` asserts it.

    An unrecognised host falls through to ``default`` rather than 404ing: a Fly
    health probe arrives on ``*.fly.dev`` or a raw Machine address, and a
    misdirected visitor is better served the public site than an error.
    """

    routes: Mapping[str, ASGIApp]
    default: ASGIApp
    primary: ASGIApp

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self.primary(scope, receive, send)
            return
        await self._select(scope)(scope, receive, send)

    def _select(self, scope: Scope) -> ASGIApp:
        for name, value in scope.get("headers", ()):
            if name.lower() == b"host":
                key = normalize_host(value.decode("latin-1"))
                return self.routes.get(key, self.default)
        return self.default
