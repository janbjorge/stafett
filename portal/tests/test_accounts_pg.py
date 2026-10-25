"""Account and login-token storage against a real Postgres.

The in-memory repositories carry the service tests; these exist because the SQL
half has constraints the dictionaries do not — one account per address, one
account per customer, and a single-use claim that has to hold under concurrency.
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
    AccountDeletedError,
    AccountService,
    LoginThrottledError,
    LoginToken,
    new_account_id,
    new_login_token_id,
)
from stafett.domain.auth import digest_secret
from stafett.domain.clock import utcnow
from stafett.domain.customers import new_customer_id
from stafett.domain.email import EmailAddress, normalize_email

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
    assert returned.customer_id == created.customer_id
    assert returned.last_login_at is not None


async def test_one_address_cannot_end_up_with_two_customers(
    service: AccountService,
) -> None:
    """Two links redeemed against the same new address must not race into two."""
    first = await service.request_login(ADDRESS)
    second = await service.request_login(ADDRESS)

    one = await service.redeem(first.secret)
    two = await service.redeem(second.secret)

    assert one is not None and two is not None
    assert one.customer_id == two.customer_id


async def test_ensure_returns_the_stored_row_on_conflict(dsn: str) -> None:
    async with open_pool(dsn) as pool:
        accounts = PgAccountRepository(pool)
        stored = await accounts.ensure(
            Account(
                id=new_account_id(),
                email=ADDRESS,
                customer_id=new_customer_id(),
                created_at=utcnow(),
            )
        )
        duplicate = await accounts.ensure(
            Account(
                id=new_account_id(),
                email=ADDRESS,
                customer_id=new_customer_id(),
                created_at=utcnow(),
            )
        )

    assert duplicate.id == stored.id
    assert duplicate.customer_id == stored.customer_id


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


# ---------------------------------------------- session revocation (ADR 0008)


async def test_signing_out_everywhere_invalidates_earlier_sessions(
    service: AccountService,
) -> None:
    account = await service.redeem((await service.request_login(ADDRESS)).secret)
    assert account is not None
    issued_at = utcnow()

    assert await service.session_is_current(account.customer_id, issued_at) is True

    await service.sign_out_everywhere(account.customer_id)

    assert await service.session_is_current(account.customer_id, issued_at) is False


async def test_a_session_issued_after_the_sign_out_survives(
    service: AccountService,
) -> None:
    """Signing out must not lock the account out of logging back in."""
    account = await service.redeem((await service.request_login(ADDRESS)).secret)
    assert account is not None
    await service.sign_out_everywhere(account.customer_id)

    later = utcnow() + timedelta(seconds=1)

    assert await service.session_is_current(account.customer_id, later) is True


async def test_signing_out_does_not_touch_another_account(
    service: AccountService,
) -> None:
    mine = await service.redeem((await service.request_login(ADDRESS)).secret)
    theirs = await service.redeem(
        (await service.request_login(EmailAddress("other@example.com"))).secret
    )
    assert mine is not None and theirs is not None
    issued_at = utcnow()

    await service.sign_out_everywhere(mine.customer_id)

    assert await service.session_is_current(theirs.customer_id, issued_at) is True


async def test_an_account_that_never_signed_out_has_every_session_current(
    service: AccountService,
) -> None:
    account = await service.redeem((await service.request_login(ADDRESS)).secret)
    assert account is not None

    assert await service.session_is_current(account.customer_id, utcnow()) is True


# ------------------------------------------- storage-layer guarantees (0042)


async def test_a_denormalized_address_is_refused_by_the_database(dsn: str) -> None:
    """Uniqueness cannot depend on one Python call site remembering to fold case."""
    import asyncpg

    async with open_pool(dsn) as pool:
        with pytest.raises(asyncpg.PostgresError):
            await pool.execute(
                """
                INSERT INTO stafett_accounts (id, email, customer_id, created_at)
                VALUES ($1, 'PERSON@example.com', $2, now())
                """,
                new_account_id(),
                new_customer_id(),
            )


async def test_a_mixed_case_address_reaches_the_same_account(
    service: AccountService,
) -> None:
    """Case folding happens once, in normalize_email, and must hold end to end."""
    first = await service.redeem((await service.request_login(ADDRESS)).secret)
    assert first is not None

    same_person = normalize_email("Person@Example.COM")
    assert same_person == ADDRESS

    second = await service.redeem((await service.request_login(same_person)).secret)

    assert second is not None
    assert second.id == first.id
    assert second.customer_id == first.customer_id


async def test_a_consumed_link_is_deleted_by_the_sweep(dsn: str) -> None:
    """A redeemed link is dead weight that still holds an email address."""
    async with open_pool(dsn) as pool:
        logins = PgLoginTokenRepository(pool)
        now = utcnow()
        token = LoginToken(
            id=new_login_token_id(),
            email=ADDRESS,
            digest=digest_secret("stl_consumed"),
            created_at=now,
            expires_at=now + timedelta(minutes=15),
        )
        await logins.insert(token)
        await logins.consume(token.id, utcnow())

        await logins.delete_expired(utcnow())

        assert await logins.find_by_digest(token.digest) is None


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


# --------------------------------------------------------- self-service delete


async def test_deleting_blocks_login_but_keeps_the_row_and_customer(
    service: AccountService,
) -> None:
    account = await service.redeem((await service.request_login(ADDRESS)).secret)
    assert account is not None

    await service.delete_account(account.customer_id)

    stored = await service.accounts.find_by_email(ADDRESS)
    assert stored is not None
    assert stored.customer_id == account.customer_id
    assert stored.deleted_at is not None

    with pytest.raises(AccountDeletedError):
        await service.request_login(ADDRESS)


async def test_deleting_invalidates_every_session(service: AccountService) -> None:
    account = await service.redeem((await service.request_login(ADDRESS)).secret)
    assert account is not None
    issued_at = utcnow()

    await service.delete_account(account.customer_id)

    assert await service.session_is_current(account.customer_id, issued_at) is False


async def test_purge_removes_only_rows_past_the_cutoff(dsn: str) -> None:
    async with open_pool(dsn) as pool:
        accounts = PgAccountRepository(pool)
        old = await accounts.ensure(
            Account(
                id=new_account_id(),
                email=EmailAddress("old@example.com"),
                customer_id=new_customer_id(),
                created_at=utcnow(),
            )
        )
        recent = await accounts.ensure(
            Account(
                id=new_account_id(),
                email=EmailAddress("recent@example.com"),
                customer_id=new_customer_id(),
                created_at=utcnow(),
            )
        )
        now = utcnow()
        await accounts.mark_deleted(old.customer_id, now - timedelta(days=31))
        await accounts.mark_deleted(recent.customer_id, now - timedelta(days=1))

        await accounts.purge_deleted_before(now - timedelta(days=30))

        assert await accounts.find_by_email(old.email) is None
        still_there = await accounts.find_by_email(recent.email)
        assert still_there is not None
        assert still_there.deleted_at is not None


async def test_the_purge_sweep_frees_the_address_for_a_fresh_signup(
    service: AccountService,
) -> None:
    """Past the retention window a delete-then-recreate mints a new customer."""
    original = await service.redeem((await service.request_login(ADDRESS)).secret)
    assert original is not None

    await service.delete_account(original.customer_id)
    await service.accounts.mark_deleted(
        original.customer_id, utcnow() - timedelta(days=31)
    )

    reissued = await service.request_login(ADDRESS)
    assert reissued.is_new_account
    recreated = await service.redeem(reissued.secret)

    assert recreated is not None
    assert recreated.customer_id != original.customer_id


async def test_the_overview_lists_every_account_newest_first(
    service: AccountService,
) -> None:
    first = normalize_email("first@example.com")
    second = normalize_email("second@example.com")
    await service.redeem((await service.request_login(first)).secret)
    await service.redeem((await service.request_login(second)).secret)
    gone = await service.redeem((await service.request_login(ADDRESS)).secret)
    assert gone is not None
    await service.delete_account(gone.customer_id)

    listed = await service.list_accounts()

    assert [a.email for a in listed] == [ADDRESS, second, first]
    # Deleted accounts stay listed, marked, so the overview counts them.
    assert listed[0].deleted_at is not None
