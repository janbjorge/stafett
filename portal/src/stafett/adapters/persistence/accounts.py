from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Protocol

import asyncpg

from stafett.domain.accounts import (
    Account,
    AccountId,
    AccountRepository,
    LoginToken,
    LoginTokenId,
    LoginTokenRepository,
)
from stafett.domain.customers import CustomerId
from stafett.domain.email import EmailAddress


class SupportsAccountSql(Protocol):
    async def execute(self, query: str, *args: object) -> object: ...

    async def fetchrow(self, query: str, *args: object) -> asyncpg.Record | None: ...

    async def fetchval(self, query: str, *args: object) -> object: ...

    async def fetch(self, query: str, *args: object) -> list[asyncpg.Record]: ...


class MemoryAccountRepository(AccountRepository):
    """Ephemeral account store for tests and demos (mirrors ADR 0001)."""

    def __init__(self) -> None:
        self._accounts: dict[EmailAddress, Account] = {}
        self._lock = asyncio.Lock()

    async def find_by_email(self, email: EmailAddress) -> Account | None:
        return self._accounts.get(email)

    async def ensure(self, account: Account) -> Account:
        async with self._lock:
            existing = self._accounts.get(account.email)
            if existing is not None:
                return existing
            self._accounts[account.email] = account
            return account

    async def touch_login(self, account_id: AccountId, at: datetime) -> None:
        async with self._lock:
            for email, account in self._accounts.items():
                if account.id == account_id:
                    self._accounts[email] = replace(account, last_login_at=at)
                    return

    async def sessions_valid_from(self, customer_id: CustomerId) -> datetime | None:
        for account in self._accounts.values():
            if account.customer_id == customer_id:
                return account.sessions_valid_from
        return None

    async def invalidate_sessions(self, customer_id: CustomerId, at: datetime) -> None:
        async with self._lock:
            for email, account in self._accounts.items():
                if account.customer_id == customer_id:
                    self._accounts[email] = replace(account, sessions_valid_from=at)
                    return

    async def mark_deleted(self, customer_id: CustomerId, at: datetime) -> None:
        async with self._lock:
            for email, account in self._accounts.items():
                if account.customer_id == customer_id:
                    self._accounts[email] = replace(account, deleted_at=at)
                    return

    async def list_all(self) -> list[Account]:
        return sorted(self._accounts.values(), key=lambda a: a.created_at, reverse=True)

    async def purge_deleted_before(self, cutoff: datetime) -> None:
        async with self._lock:
            for email in [
                email
                for email, account in self._accounts.items()
                if account.deleted_at is not None and account.deleted_at <= cutoff
            ]:
                del self._accounts[email]


class MemoryLoginTokenRepository(LoginTokenRepository):
    def __init__(self) -> None:
        self._tokens: dict[LoginTokenId, LoginToken] = {}
        self._lock = asyncio.Lock()

    async def insert(self, token: LoginToken) -> None:
        async with self._lock:
            self._tokens[token.id] = token

    async def find_by_digest(self, digest: bytes) -> LoginToken | None:
        return next(
            (token for token in self._tokens.values() if token.digest == digest),
            None,
        )

    async def consume(self, token_id: LoginTokenId, at: datetime) -> bool:
        async with self._lock:
            token = self._tokens.get(token_id)
            if token is None or token.consumed_at is not None:
                return False
            self._tokens[token_id] = replace(token, consumed_at=at)
            return True

    async def last_issued_at(self, email: EmailAddress) -> datetime | None:
        issued = [
            token.created_at
            for token in self._tokens.values()
            if token.email == email and token.consumed_at is None
        ]
        return max(issued) if issued else None

    async def delete_expired(self, cutoff: datetime) -> None:
        async with self._lock:
            for token_id in [
                token.id
                for token in self._tokens.values()
                if token.expires_at <= cutoff or token.consumed_at is not None
            ]:
                self._tokens.pop(token_id, None)


@dataclass(frozen=True, slots=True)
class AccountQueries:
    connection: SupportsAccountSql

    async def find_by_email(self, email: EmailAddress) -> Account | None:
        row = await self.connection.fetchrow(
            """
            SELECT * FROM stafett_accounts WHERE email = $1
            """,
            str(email),
        )
        return None if row is None else _account_from_record(row)

    async def ensure(self, account: Account) -> Account:
        # Two links redeemed at the same moment race here. The insert loses
        # quietly, and the follow-up read returns whichever row won, so the
        # address still owns exactly one customer.
        row = await self.connection.fetchrow(
            """
            INSERT INTO stafett_accounts (
                id, email, customer_id, created_at, last_login_at
            )
            VALUES ($1, $2, $3, $4, $5)
            ON CONFLICT (email) DO NOTHING
            RETURNING *
            """,
            account.id,
            str(account.email),
            str(account.customer_id),
            account.created_at,
            account.last_login_at,
        )
        if row is not None:
            return _account_from_record(row)

        stored = await self.find_by_email(account.email)
        assert stored is not None, "insert conflicted but the row is not there"
        return stored

    async def touch_login(self, account_id: AccountId, at: datetime) -> None:
        await self.connection.execute(
            """
            UPDATE stafett_accounts SET last_login_at = $2 WHERE id = $1
            """,
            account_id,
            at,
        )

    async def sessions_valid_from(self, customer_id: CustomerId) -> datetime | None:
        """Read on every authenticated dashboard request.

        One lookup on the unique ``(customer_id)`` index of a table with one row
        per account, which is what makes a signed cookie revocable at all.
        """
        value = await self.connection.fetchval(
            """
            SELECT sessions_valid_from FROM stafett_accounts WHERE customer_id = $1
            """,
            str(customer_id),
        )
        assert value is None or isinstance(value, datetime)
        return value

    async def invalidate_sessions(self, customer_id: CustomerId, at: datetime) -> None:
        await self.connection.execute(
            """
            UPDATE stafett_accounts SET sessions_valid_from = $2 WHERE customer_id = $1
            """,
            str(customer_id),
            at,
        )

    async def mark_deleted(self, customer_id: CustomerId, at: datetime) -> None:
        await self.connection.execute(
            """
            UPDATE stafett_accounts SET deleted_at = $2 WHERE customer_id = $1
            """,
            str(customer_id),
            at,
        )

    async def list_all(self) -> list[Account]:
        rows = await self.connection.fetch(
            """
            SELECT * FROM stafett_accounts ORDER BY created_at DESC, id
            """
        )
        return [_account_from_record(row) for row in rows]

    async def purge_deleted_before(self, cutoff: datetime) -> None:
        await self.connection.execute(
            """
            DELETE FROM stafett_accounts
            WHERE deleted_at IS NOT NULL AND deleted_at <= $1
            """,
            cutoff,
        )


@dataclass(frozen=True, slots=True)
class LoginTokenQueries:
    connection: SupportsAccountSql

    async def insert(self, token: LoginToken) -> None:
        await self.connection.execute(
            """
            INSERT INTO stafett_login_tokens (
                id, email, digest, created_at, expires_at, consumed_at
            )
            VALUES ($1, $2, $3, $4, $5, $6)
            """,
            token.id,
            str(token.email),
            token.digest,
            token.created_at,
            token.expires_at,
            token.consumed_at,
        )

    async def find_by_digest(self, digest: bytes) -> LoginToken | None:
        row = await self.connection.fetchrow(
            """
            SELECT * FROM stafett_login_tokens WHERE digest = $1
            """,
            digest,
        )
        return None if row is None else _login_token_from_record(row)

    async def consume(self, token_id: LoginTokenId, at: datetime) -> bool:
        """Claim the token, or report that somebody else already did.

        The ``consumed_at IS NULL`` predicate is what makes a link single-use
        under concurrency: exactly one of two simultaneous clicks updates a row.
        """
        result = await self.connection.execute(
            """
            UPDATE stafett_login_tokens
            SET consumed_at = $2
            WHERE id = $1 AND consumed_at IS NULL
            """,
            token_id,
            at,
        )
        return result == "UPDATE 1"

    async def last_issued_at(self, email: EmailAddress) -> datetime | None:
        value = await self.connection.fetchval(
            """
            SELECT max(created_at)
            FROM stafett_login_tokens
            WHERE email = $1 AND consumed_at IS NULL
            """,
            str(email),
        )
        assert value is None or isinstance(value, datetime)
        return value

    async def delete_expired(self, cutoff: datetime) -> None:
        """Drop links that can no longer be redeemed.

        Consumed rows go too, not just expired ones: a redeemed link is dead
        weight that still holds an email address, and the throttle already
        ignores consumed rows (``last_issued_at``), so removing them changes no
        behaviour.
        """
        await self.connection.execute(
            """
            DELETE FROM stafett_login_tokens
            WHERE expires_at <= $1 OR consumed_at IS NOT NULL
            """,
            cutoff,
        )


def _account_from_record(row: asyncpg.Record) -> Account:
    return Account(
        id=AccountId(row["id"]),
        email=EmailAddress(row["email"]),
        customer_id=CustomerId(row["customer_id"]),
        created_at=row["created_at"],
        last_login_at=row["last_login_at"],
        sessions_valid_from=row["sessions_valid_from"],
        deleted_at=row["deleted_at"],
    )


def _login_token_from_record(row: asyncpg.Record) -> LoginToken:
    return LoginToken(
        id=LoginTokenId(row["id"]),
        email=EmailAddress(row["email"]),
        digest=bytes(row["digest"]),
        created_at=row["created_at"],
        expires_at=row["expires_at"],
        consumed_at=row["consumed_at"],
    )


class PgAccountRepository(AccountRepository):
    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def find_by_email(self, email: EmailAddress) -> Account | None:
        async with self._pool.acquire() as connection:
            return await AccountQueries(connection).find_by_email(email)

    async def ensure(self, account: Account) -> Account:
        async with self._pool.acquire() as connection:
            return await AccountQueries(connection).ensure(account)

    async def touch_login(self, account_id: AccountId, at: datetime) -> None:
        async with self._pool.acquire() as connection:
            await AccountQueries(connection).touch_login(account_id, at)

    async def sessions_valid_from(self, customer_id: CustomerId) -> datetime | None:
        async with self._pool.acquire() as connection:
            return await AccountQueries(connection).sessions_valid_from(customer_id)

    async def invalidate_sessions(self, customer_id: CustomerId, at: datetime) -> None:
        async with self._pool.acquire() as connection:
            await AccountQueries(connection).invalidate_sessions(customer_id, at)

    async def mark_deleted(self, customer_id: CustomerId, at: datetime) -> None:
        async with self._pool.acquire() as connection:
            await AccountQueries(connection).mark_deleted(customer_id, at)

    async def list_all(self) -> list[Account]:
        async with self._pool.acquire() as connection:
            return await AccountQueries(connection).list_all()

    async def purge_deleted_before(self, cutoff: datetime) -> None:
        async with self._pool.acquire() as connection:
            await AccountQueries(connection).purge_deleted_before(cutoff)


class PgLoginTokenRepository(LoginTokenRepository):
    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def insert(self, token: LoginToken) -> None:
        async with self._pool.acquire() as connection:
            await LoginTokenQueries(connection).insert(token)

    async def find_by_digest(self, digest: bytes) -> LoginToken | None:
        async with self._pool.acquire() as connection:
            return await LoginTokenQueries(connection).find_by_digest(digest)

    async def consume(self, token_id: LoginTokenId, at: datetime) -> bool:
        async with self._pool.acquire() as connection:
            return await LoginTokenQueries(connection).consume(token_id, at)

    async def last_issued_at(self, email: EmailAddress) -> datetime | None:
        async with self._pool.acquire() as connection:
            return await LoginTokenQueries(connection).last_issued_at(email)

    async def delete_expired(self, cutoff: datetime) -> None:
        async with self._pool.acquire() as connection:
            await LoginTokenQueries(connection).delete_expired(cutoff)
