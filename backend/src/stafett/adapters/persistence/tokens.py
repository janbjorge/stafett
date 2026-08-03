"""API-token repositories for local use and Postgres."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Protocol

import asyncpg

from stafett.domain.auth import ApiToken, ApiTokenId, ApiTokenRepository
from stafett.domain.jobs.models import TenantId


class SupportsTokenSql(Protocol):
    async def execute(self, query: str, *args: object) -> object: ...

    async def fetch(self, query: str, *args: object) -> list[asyncpg.Record]: ...

    async def fetchrow(self, query: str, *args: object) -> asyncpg.Record | None: ...


class MemoryApiTokenRepository(ApiTokenRepository):
    """Ephemeral token store for tests and demos (mirrors ADR 0005)."""

    def __init__(self) -> None:
        self._tokens: dict[ApiTokenId, ApiToken] = {}
        self._lock = asyncio.Lock()

    async def insert(self, token: ApiToken) -> None:
        async with self._lock:
            self._tokens[token.id] = token

    async def list_active(self, tenant_id: TenantId) -> Sequence[ApiToken]:
        return sorted(
            (
                token
                for token in self._tokens.values()
                if token.tenant_id == tenant_id and token.revoked_at is None
            ),
            key=lambda token: token.created_at,
            reverse=True,
        )

    async def find_active(self, digest: bytes) -> ApiToken | None:
        return next(
            (
                token
                for token in self._tokens.values()
                if token.digest == digest and token.revoked_at is None
            ),
            None,
        )

    async def revoke(
        self, tenant_id: TenantId, token_id: ApiTokenId, revoked_at: datetime
    ) -> bool:
        async with self._lock:
            token = self._tokens.get(token_id)
            if (
                token is None
                or token.tenant_id != tenant_id
                or token.revoked_at is not None
            ):
                return False
            self._tokens[token_id] = replace(token, revoked_at=revoked_at)
            return True

    async def touch(self, token_id: ApiTokenId, used_at: datetime) -> None:
        async with self._lock:
            token = self._tokens.get(token_id)
            if token is not None:
                self._tokens[token_id] = replace(token, last_used_at=used_at)


@dataclass(frozen=True, slots=True)
class ApiTokenQueries:
    connection: SupportsTokenSql

    async def insert(self, token: ApiToken) -> None:
        await self.connection.execute(
            """
            INSERT INTO stafett_api_tokens (
                id, tenant_id, name, prefix, digest, created_at, revoked_at
            )
            VALUES ($1, $2, $3, $4, $5, $6, $7)
            """,
            token.id,
            str(token.tenant_id),
            token.name,
            token.prefix,
            token.digest,
            token.created_at,
            token.revoked_at,
        )

    async def list_active(self, tenant_id: TenantId) -> Sequence[ApiToken]:
        rows = await self.connection.fetch(
            """
            SELECT *
            FROM stafett_api_tokens
            WHERE tenant_id = $1 AND revoked_at IS NULL
            ORDER BY created_at DESC
            """,
            str(tenant_id),
        )
        return [_token_from_record(row) for row in rows]

    async def find_active(self, digest: bytes) -> ApiToken | None:
        row = await self.connection.fetchrow(
            """
            SELECT *
            FROM stafett_api_tokens
            WHERE digest = $1 AND revoked_at IS NULL
            """,
            digest,
        )
        return None if row is None else _token_from_record(row)

    async def revoke(
        self, tenant_id: TenantId, token_id: ApiTokenId, revoked_at: datetime
    ) -> bool:
        result = await self.connection.execute(
            """
            UPDATE stafett_api_tokens
            SET revoked_at = $3
            WHERE tenant_id = $1 AND id = $2 AND revoked_at IS NULL
            """,
            str(tenant_id),
            token_id,
            revoked_at,
        )
        return result == "UPDATE 1"

    async def touch(self, token_id: ApiTokenId, used_at: datetime) -> None:
        await self.connection.execute(
            """
            UPDATE stafett_api_tokens
            SET last_used_at = $2
            WHERE id = $1
            """,
            token_id,
            used_at,
        )


def _token_from_record(row: asyncpg.Record) -> ApiToken:
    return ApiToken(
        id=ApiTokenId(row["id"]),
        tenant_id=TenantId(row["tenant_id"]),
        name=row["name"],
        prefix=row["prefix"],
        digest=bytes(row["digest"]),
        created_at=row["created_at"],
        revoked_at=row["revoked_at"],
        last_used_at=row["last_used_at"],
    )


class PgApiTokenRepository(ApiTokenRepository):
    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def insert(self, token: ApiToken) -> None:
        async with self._pool.acquire() as connection:
            await ApiTokenQueries(connection).insert(token)

    async def list_active(self, tenant_id: TenantId) -> Sequence[ApiToken]:
        async with self._pool.acquire() as connection:
            return await ApiTokenQueries(connection).list_active(tenant_id)

    async def find_active(self, digest: bytes) -> ApiToken | None:
        async with self._pool.acquire() as connection:
            return await ApiTokenQueries(connection).find_active(digest)

    async def revoke(
        self, tenant_id: TenantId, token_id: ApiTokenId, revoked_at: datetime
    ) -> bool:
        async with self._pool.acquire() as connection:
            return await ApiTokenQueries(connection).revoke(
                tenant_id, token_id, revoked_at
            )

    async def touch(self, token_id: ApiTokenId, used_at: datetime) -> None:
        async with self._pool.acquire() as connection:
            await ApiTokenQueries(connection).touch(token_id, used_at)
