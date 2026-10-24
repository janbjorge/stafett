"""Failed-authentication ledger for local use and Postgres (ADR 0008).

Postgres rather than an in-process counter because gunicorn runs several
workers: a per-process budget is really `workers × budget`, and it resets on
every deploy — which is to say, whenever an attacker's traffic prompts one.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

import asyncpg

from stafett.domain.ratelimit import AttemptScope, AttemptWindow, AuthAttemptPort


class SupportsAttemptSql(Protocol):
    async def execute(self, query: str, *args: object) -> object: ...

    async def fetchrow(self, query: str, *args: object) -> asyncpg.Record | None: ...


class MemoryAuthAttempts(AuthAttemptPort):
    """Ephemeral ledger for tests and the in-memory app.

    Per process, so it is a real limit only in a single-process deployment.
    That is the same trade the rest of the in-memory adapters make (ADR 0001).
    """

    def __init__(self) -> None:
        self._attempts: dict[tuple[AttemptScope, bytes], list[datetime]] = {}
        self._lock = asyncio.Lock()

    async def record(self, scope: AttemptScope, subject: bytes, at: datetime) -> None:
        async with self._lock:
            self._attempts.setdefault((scope, subject), []).append(at)

    async def recent(
        self, scope: AttemptScope, subject: bytes, *, since: datetime
    ) -> AttemptWindow:
        inside = [at for at in self._attempts.get((scope, subject), []) if at >= since]
        return AttemptWindow(count=len(inside), oldest_at=min(inside, default=None))

    async def clear(self, scope: AttemptScope, subject: bytes) -> None:
        async with self._lock:
            self._attempts.pop((scope, subject), None)

    async def delete_before(self, cutoff: datetime) -> None:
        async with self._lock:
            for key, moments in list(self._attempts.items()):
                kept = [at for at in moments if at >= cutoff]
                if kept:
                    self._attempts[key] = kept
                else:
                    del self._attempts[key]


@dataclass(frozen=True, slots=True)
class AuthAttemptQueries:
    connection: SupportsAttemptSql

    async def record(self, scope: AttemptScope, subject: bytes, at: datetime) -> None:
        await self.connection.execute(
            """
            INSERT INTO stafett_auth_attempts (scope, subject_digest, created_at)
            VALUES ($1, $2, $3)
            """,
            str(scope),
            subject,
            at,
        )

    async def recent(
        self, scope: AttemptScope, subject: bytes, *, since: datetime
    ) -> AttemptWindow:
        """Count and oldest in one round trip, on the lookup index.

        Half-open on the lower bound (ADR 0006), so an attempt landing exactly
        on the boundary is counted once rather than in two adjacent windows.
        """
        row = await self.connection.fetchrow(
            """
            SELECT count(*) AS attempts, min(created_at) AS oldest
            FROM stafett_auth_attempts
            WHERE scope = $1 AND subject_digest = $2 AND created_at >= $3
            """,
            str(scope),
            subject,
            since,
        )
        if row is None:
            return AttemptWindow(count=0)
        return AttemptWindow(count=int(row["attempts"]), oldest_at=row["oldest"])

    async def clear(self, scope: AttemptScope, subject: bytes) -> None:
        await self.connection.execute(
            """
            DELETE FROM stafett_auth_attempts
            WHERE scope = $1 AND subject_digest = $2
            """,
            str(scope),
            subject,
        )

    async def delete_before(self, cutoff: datetime) -> None:
        await self.connection.execute(
            """
            DELETE FROM stafett_auth_attempts WHERE created_at < $1
            """,
            cutoff,
        )


class PgAuthAttempts(AuthAttemptPort):
    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def record(self, scope: AttemptScope, subject: bytes, at: datetime) -> None:
        async with self._pool.acquire() as connection:
            await AuthAttemptQueries(connection).record(scope, subject, at)

    async def recent(
        self, scope: AttemptScope, subject: bytes, *, since: datetime
    ) -> AttemptWindow:
        async with self._pool.acquire() as connection:
            return await AuthAttemptQueries(connection).recent(
                scope, subject, since=since
            )

    async def clear(self, scope: AttemptScope, subject: bytes) -> None:
        async with self._pool.acquire() as connection:
            await AuthAttemptQueries(connection).clear(scope, subject)

    async def delete_before(self, cutoff: datetime) -> None:
        async with self._pool.acquire() as connection:
            await AuthAttemptQueries(connection).delete_before(cutoff)
