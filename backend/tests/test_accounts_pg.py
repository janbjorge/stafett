"""Account and login-token storage against a real Postgres.

The in-memory repositories carry the service tests; these exist because the SQL
half has constraints the dictionaries do not — one account per address, one
account per tenant, and a single-use claim that has to hold under concurrency.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import timedelta

import pytest
import pytest_asyncio

from stafett.adapters.persistence import open_pool
from stafett.adapters.persistence.accounts import (
    PgAccountRepository,
    PgLoginTokenRepository,
)
from stafett.domain.accounts import (
    Account,
    AccountService,
    LoginThrottledError,
    LoginToken,
    new_account_id,
    new_login_token_id,
)
from stafett.domain.auth import digest_secret
from stafett.domain.email import EmailAddress
from stafett.domain.jobs.models import new_tenant_id, utcnow

ADDRESS = EmailAddress("person@example.com")


@pytest_asyncio.fixture
async def service(dsn: str) -> AsyncIterator[AccountService]:
    async with open_pool(dsn) as pool:
        yield AccountService(
            accounts=PgAccountRepository(pool),
            logins=PgLoginTokenRepository(pool),
            min_interval=timedelta(0),
        )


async def test_signup_and_return_visit_keep_one_account(
    service: AccountService,
) -> None:
    created = await service.redeem((await service.request_login(ADDRESS)).secret)
    returned = await service.redeem((await service.request_login(ADDRESS)).secret)

    assert created is not None and returned is not None
    assert returned.id == created.id
    assert returned.tenant_id == created.tenant_id
    assert returned.last_login_at is not None


async def test_one_address_cannot_end_up_with_two_tenants(
    service: AccountService,
) -> None:
    """Two links redeemed against the same new address must not race into two."""
    first = await service.request_login(ADDRESS)
    second = await service.request_login(ADDRESS)

    one = await service.redeem(first.secret)
    two = await service.redeem(second.secret)

    assert one is not None and two is not None
    assert one.tenant_id == two.tenant_id


async def test_ensure_returns_the_stored_row_on_conflict(dsn: str) -> None:
    async with open_pool(dsn) as pool:
        accounts = PgAccountRepository(pool)
        stored = await accounts.ensure(
            Account(
                id=new_account_id(),
                email=ADDRESS,
                tenant_id=new_tenant_id(),
                created_at=utcnow(),
            )
        )
        duplicate = await accounts.ensure(
            Account(
                id=new_account_id(),
                email=ADDRESS,
                tenant_id=new_tenant_id(),
                created_at=utcnow(),
            )
        )

    assert duplicate.id == stored.id
    assert duplicate.tenant_id == stored.tenant_id


async def test_a_link_is_consumed_exactly_once(dsn: str) -> None:
    async with open_pool(dsn) as pool:
        logins = PgLoginTokenRepository(pool)
        now = utcnow()
        token = LoginToken(
            id=new_login_token_id(),
            email=ADDRESS,
            digest=digest_secret("stl_secret"),
            created_at=now,
            expires_at=now + timedelta(minutes=15),
        )
        await logins.insert(token)

        assert await logins.consume(token.id, utcnow()) is True
        # The second click loses: the UPDATE matches no row.
        assert await logins.consume(token.id, utcnow()) is False


async def test_expired_links_are_deleted_and_pending_ones_are_not(dsn: str) -> None:
    async with open_pool(dsn) as pool:
        logins = PgLoginTokenRepository(pool)
        now = utcnow()
        expired = LoginToken(
            id=new_login_token_id(),
            email=ADDRESS,
            digest=digest_secret("stl_expired"),
            created_at=now - timedelta(hours=1),
            expires_at=now - timedelta(minutes=45),
        )
        pending = LoginToken(
            id=new_login_token_id(),
            email=ADDRESS,
            digest=digest_secret("stl_pending"),
            created_at=now,
            expires_at=now + timedelta(minutes=15),
        )
        await logins.insert(expired)
        await logins.insert(pending)

        await logins.delete_expired(utcnow())

        assert await logins.find_by_digest(expired.digest) is None
        assert await logins.find_by_digest(pending.digest) is not None


async def test_last_issued_at_ignores_consumed_links(dsn: str) -> None:
    async with open_pool(dsn) as pool:
        logins = PgLoginTokenRepository(pool)
        now = utcnow()
        token = LoginToken(
            id=new_login_token_id(),
            email=ADDRESS,
            digest=digest_secret("stl_secret"),
            created_at=now,
            expires_at=now + timedelta(minutes=15),
        )
        await logins.insert(token)
        assert await logins.last_issued_at(ADDRESS) is not None

        await logins.consume(token.id, utcnow())

        # Logging out and back in must not be throttled by the link just used.
        assert await logins.last_issued_at(ADDRESS) is None


async def test_the_throttle_window_is_enforced_per_address(dsn: str) -> None:
    async with open_pool(dsn) as pool:
        service = AccountService(
            accounts=PgAccountRepository(pool),
            logins=PgLoginTokenRepository(pool),
            min_interval=timedelta(minutes=1),
        )
        await service.request_login(ADDRESS)

        with pytest.raises(LoginThrottledError):
            await service.request_login(ADDRESS)

        assert await service.request_login(EmailAddress("other@example.com"))


async def test_the_sweep_keeps_a_pending_link(dsn: str) -> None:
    async with open_pool(dsn) as pool:
        logins = PgLoginTokenRepository(pool)
        now = utcnow()
        token = LoginToken(
            id=new_login_token_id(),
            email=ADDRESS,
            digest=digest_secret("stl_pending"),
            created_at=now,
            expires_at=now + timedelta(minutes=15),
        )
        await logins.insert(token)

        await logins.delete_expired(utcnow())

        assert await logins.find_by_digest(token.digest) is not None
