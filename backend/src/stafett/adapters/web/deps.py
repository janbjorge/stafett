"""Request-scoped access to the control plane's collaborators.

Everything is read off ``app.state``, which the composition root populates, so
the router never constructs an adapter itself (ADR 0007).
"""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import HTTPException, Request, status

from stafett.adapters.events import JobEventBroker
from stafett.domain.accounts import AccountService
from stafett.domain.auth import ApiTokenService
from stafett.domain.billing import BillingService
from stafett.domain.email import EmailSender
from stafett.domain.jobs.ports.input import JobServicePort
from stafett.domain.jobs.ports.output import AttemptHistoryPort, JobReadPort
from stafett.domain.jobs.service import ReplayService
from stafett.domain.ratelimit import AuthThrottle
from stafett.domain.schedules.ports import ScheduleServicePort


class ControlPlaneUnavailableError(HTTPException):
    """Raised when the dashboard is mounted but its collaborators are missing."""

    def __init__(self, what: str) -> None:
        super().__init__(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"control plane {what} is not configured",
        )


@dataclass(frozen=True, slots=True)
class ControlPlane:
    """The set of collaborators a control-plane request needs."""

    jobs: JobServicePort
    schedules: ScheduleServicePort
    reads: JobReadPort
    attempts: AttemptHistoryPort
    replay: ReplayService
    tokens: ApiTokenService
    billing: BillingService
    # None when no Postgres listener is available, e.g. the in-memory dev app.
    # The SSE endpoint reports 501 rather than pretending to stream.
    broker: JobEventBroker | None = None


@dataclass(frozen=True, slots=True)
class LoginServices:
    """What the passwordless login routes need (ADR 0037).

    Separate from ``ControlPlane`` on purpose: these are reachable before a
    session exists, and the control plane's collaborators are not.
    """

    accounts: AccountService
    email: EmailSender
    # Brute-force limits on the login surface (ADR 0042). Lives here rather
    # than in the domain service because it keys on the client address, which
    # only the transport knows.
    throttle: AuthThrottle


def login_services(request: Request) -> LoginServices:
    services = getattr(request.app.state, "login_services", None)
    if services is None:
        raise ControlPlaneUnavailableError("login")
    assert isinstance(services, LoginServices)
    return services


def control_plane(request: Request) -> ControlPlane:
    plane = getattr(request.app.state, "control_plane", None)
    if plane is None:
        raise ControlPlaneUnavailableError("backend")
    assert isinstance(plane, ControlPlane)
    return plane
