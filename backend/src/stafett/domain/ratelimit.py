"""Brute-force limits on the login surface (ADR 0042).

The enqueue limiter (``domain/jobs/limits.py``) keys on a tenant, which the
login surface does not have yet — that is the whole point of logging in. So
this keys on whatever identifies the caller, normally the client address, and
counts *failures* rather than requests: a successful login clears the counter,
so somebody typing their own password wrong twice is never punished for a
neighbour's guessing.

The subject is stored as a digest, never in the clear. An IP is personal data
and an email address is the thing the login-token sweep exists to remove; a
counter has no business holding either.

Shared counting matters: gunicorn runs several workers, and a per-process
counter multiplies every budget by the worker count and forgets it on deploy.
The port is therefore expected to be backed by Postgres in production.
"""

from __future__ import annotations

import enum
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from math import ceil
from typing import Protocol

from stafett.domain.auth import digest_secret
from stafett.domain.jobs.models import utcnow


class AttemptScope(enum.StrEnum):
    """What is being guessed. Separate budgets, separate counters."""

    password = "password"
    link_request = "link_request"
    link_verify = "link_verify"


@dataclass(frozen=True, slots=True)
class AttemptWindow:
    """How many failures a subject has accumulated, and when the oldest was."""

    count: int
    oldest_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class AttemptLimit:
    max_attempts: int
    window: timedelta


class TooManyAttemptsError(Exception):
    """The caller has burned its budget for this scope."""

    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__("too many attempts")
        self.retry_after_seconds = retry_after_seconds


def default_limits() -> Mapping[AttemptScope, AttemptLimit]:
    """Budgets per client address.

    Deliberately generous against a human and hopeless against a script. The
    password budget is the tightest because it is the only place a guess can
    succeed by luck; the link-verify budget guards a 32-byte secret, where the
    limit is a backstop rather than the control.
    """
    return {
        AttemptScope.password: AttemptLimit(10, timedelta(minutes=15)),
        AttemptScope.link_request: AttemptLimit(10, timedelta(hours=1)),
        AttemptScope.link_verify: AttemptLimit(30, timedelta(minutes=15)),
    }


class AuthAttemptPort(Protocol):
    async def record(
        self, scope: AttemptScope, subject: bytes, at: datetime
    ) -> None: ...

    async def recent(
        self, scope: AttemptScope, subject: bytes, *, since: datetime
    ) -> AttemptWindow: ...

    async def clear(self, scope: AttemptScope, subject: bytes) -> None: ...

    async def delete_before(self, cutoff: datetime) -> None: ...


@dataclass(frozen=True, slots=True)
class AuthThrottle:
    """Counts failed authentication attempts and refuses once a budget is gone."""

    attempts: AuthAttemptPort
    limits: Mapping[AttemptScope, AttemptLimit] = field(default_factory=default_limits)

    async def guard(self, scope: AttemptScope, subject: str) -> None:
        """Raise ``TooManyAttemptsError`` if this subject is out of budget.

        Any store failure propagates rather than being swallowed: a limiter that
        fails open is not a limiter, and an unreachable database is exactly when
        an attacker would like the counting to stop.
        """
        limit = self.limits[scope]
        now = utcnow()
        window = await self.attempts.recent(
            scope, subject_digest(subject), since=now - limit.window
        )
        if window.count >= limit.max_attempts:
            raise TooManyAttemptsError(
                _seconds_until_budget_frees(window.oldest_at, now, limit.window)
            )

    async def record_failure(self, scope: AttemptScope, subject: str) -> None:
        now = utcnow()
        await self.attempts.record(scope, subject_digest(subject), now)
        # Opportunistic sweep on an indexed column, so the ledger cannot grow
        # without a scheduled job to trim it.
        await self.attempts.delete_before(now - self._longest_window())

    async def clear(self, scope: AttemptScope, subject: str) -> None:
        """Forget this subject's failures. Called when it authenticates."""
        await self.attempts.clear(scope, subject_digest(subject))

    def _longest_window(self) -> timedelta:
        return max(limit.window for limit in self.limits.values())


def subject_digest(subject: str) -> bytes:
    """Hash the identifier, so the ledger holds no address of any kind."""
    return digest_secret(subject)


def _seconds_until_budget_frees(
    oldest_at: datetime | None, now: datetime, window: timedelta
) -> int:
    if oldest_at is None:
        return int(window.total_seconds())
    return max(1, ceil((oldest_at + window - now).total_seconds()))
