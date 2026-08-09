"""Session freshness and revocation, enforced once for every request.

A signed cookie is self-contained: the browser holds it, we only verify it. That
buys statelessness and costs the two things OWASP Session Management asks for —
an idle timeout the server enforces, and a logout that actually ends the session
rather than asking the browser to forget it.

Both are bolted on here rather than in each handler:

* ``iat``/``seen`` claims give absolute and idle expiry, pure arithmetic.
* ``sessions_valid_from`` on the account gives revocation: signing out
  invalidates every session issued before that instant, on every device and
  every worker, at the cost of one indexed lookup per authenticated request.

The middleware does not reject anything. It **empties** the session, which is
the state every existing guard already handles — ``is_authenticated`` goes
false, ``_require_operator`` bounces to the login form, ``current_tenant`` falls
back. A handler cannot forget a check it never has to make.
"""

from __future__ import annotations

import logging

from starlette.types import ASGIApp, Receive, Scope, Send

from stafett.adapters.web.deps import LoginServices
from stafett.adapters.web.security import (
    SESSION_TENANT_KEY,
    session_is_stale,
    session_issued_at,
    touch_session,
)
from stafett.domain.jobs.models import TenantId, utcnow

_log = logging.getLogger(__name__)

# An SSE connection stays open for hours without the operator touching
# anything. Letting it refresh the idle claim would mean an open tab never
# times out, which is precisely the case the idle timeout exists for.
NON_REFRESHING_PREFIX = "/events/"


class SessionFreshnessMiddleware:
    """Expire idle, aged, and revoked sessions before a route sees them."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or "session" not in scope:
            await self.app(scope, receive, send)
            return

        session = scope["session"]
        now = utcnow()

        if session_is_stale(session, now=now):
            session.clear()
        elif await self._revoked(scope, session):
            session.clear()
        elif not str(scope.get("path", "")).startswith(NON_REFRESHING_PREFIX):
            touch_session(session, now=now)

        await self.app(scope, receive, send)

    async def _revoked(self, scope: Scope, session: dict[str, object]) -> bool:
        """Whether this session predates its account signing out everywhere.

        Only customer sessions have an account behind them; a staff password
        session has nothing to revoke against and is governed by the two clocks
        alone.
        """
        tenant = session.get(SESSION_TENANT_KEY)
        issued_at = session_issued_at(session)
        if not isinstance(tenant, str) or issued_at is None:
            return False

        services = getattr(scope["app"].state, "login_services", None)
        if not isinstance(services, LoginServices):
            return False

        try:
            return not await services.accounts.session_is_current(
                TenantId(tenant), issued_at
            )
        except Exception:
            # Fail closed. A dashboard that keeps honouring cookies because its
            # database is unreachable is exactly the window an attacker with a
            # stolen cookie wants. The operator sees a login page instead.
            _log.warning(
                "session revocation check failed; treating the session as ended",
                exc_info=True,
            )
            return True
