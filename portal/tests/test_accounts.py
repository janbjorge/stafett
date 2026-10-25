"""Passwordless login: issuing links, redeeming them, and minting customers."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from stafett.adapters.persistence.accounts import (
    MemoryAccountRepository,
    MemoryLoginTokenRepository,
)
from stafett.domain.accounts import (
    LOGIN_SECRET_PREFIX,
    AccountDeletedError,
    AccountService,
    LoginThrottledError,
    SignupClosedError,
)
from stafett.domain.auth import digest_secret
from stafett.domain.clock import utcnow
from stafett.domain.customers import is_public_customer_id
from stafett.domain.email import EmailAddress

ADDRESS = EmailAddress("person@example.com")
OTHER = EmailAddress("other@example.com")


def _service(**kwargs: object) -> AccountService:
    return AccountService(
        accounts=MemoryAccountRepository(),
        logins=MemoryLoginTokenRepository(),
        **kwargs,  # type: ignore[arg-type]
    )


async def test_first_redeem_creates_an_account_with_a_minted_customer() -> None:
    service = _service()
    issued = await service.request_login(ADDRESS)
    assert issued.is_new_account

    account = await service.redeem(issued.secret)

    assert account is not None
    assert account.email == ADDRESS
    # Minted, never derived from the address: the customer id is published to
    # every delivery destination (ADR 0001).
    assert is_public_customer_id(account.customer_id)
    assert ADDRESS not in account.customer_id


async def test_returning_login_keeps_the_same_customer() -> None:
    service = _service()
    first = await service.redeem((await service.request_login(ADDRESS)).secret)

    reissued = await service.request_login(ADDRESS)
    assert not reissued.is_new_account
    second = await service.redeem(reissued.secret)

    assert first is not None and second is not None
    assert second.customer_id == first.customer_id
    assert second.id == first.id


async def test_two_accounts_get_different_customers() -> None:
    service = _service()
    one = await service.redeem((await service.request_login(ADDRESS)).secret)
    two = await service.redeem((await service.request_login(OTHER)).secret)

    assert one is not None and two is not None
    assert one.customer_id != two.customer_id


async def test_a_link_works_exactly_once() -> None:
    service = _service()
    issued = await service.request_login(ADDRESS)

    assert await service.redeem(issued.secret) is not None
    assert await service.redeem(issued.secret) is None


async def test_an_expired_link_is_refused() -> None:
    service = _service(ttl=timedelta(minutes=15))
    issued = await service.request_login(ADDRESS)

    # Age the stored token rather than the clock.
    stale = replace(
        issued.token,
        created_at=issued.token.created_at - timedelta(hours=1),
        expires_at=utcnow() - timedelta(seconds=1),
    )
    await service.logins.insert(stale)

    assert await service.redeem(issued.secret) is None


async def test_unknown_and_malformed_secrets_are_refused() -> None:
    service = _service()
    await service.request_login(ADDRESS)

    assert await service.redeem("") is None
    assert await service.redeem("not-a-stafett-secret") is None
    assert await service.redeem(f"{LOGIN_SECRET_PREFIX}wrong") is None


async def test_only_the_digest_of_the_secret_is_stored() -> None:
    service = _service()
    issued = await service.request_login(ADDRESS)

    assert issued.secret.startswith(LOGIN_SECRET_PREFIX)
    assert issued.token.digest == digest_secret(issued.secret)
    stored = await service.logins.find_by_digest(issued.token.digest)
    assert stored is not None
    assert issued.secret not in repr(stored)


async def test_a_second_link_inside_the_window_is_throttled() -> None:
    service = _service(min_interval=timedelta(minutes=1))
    await service.request_login(ADDRESS)

    with pytest.raises(LoginThrottledError) as caught:
        await service.request_login(ADDRESS)
    assert 0 < caught.value.retry_after_seconds <= 60


async def test_throttling_is_per_address() -> None:
    service = _service(min_interval=timedelta(minutes=1))
    await service.request_login(ADDRESS)
    # Somebody else asking must not be blocked by the first request.
    assert await service.request_login(OTHER) is not None


async def test_a_consumed_link_does_not_throttle_the_next_request() -> None:
    service = _service(min_interval=timedelta(minutes=1))
    first = await service.request_login(ADDRESS)
    await service.redeem(first.secret)

    # Logging out and straight back in is a normal thing to do.
    assert await service.request_login(ADDRESS) is not None


async def test_expired_links_are_swept_when_the_next_one_is_issued() -> None:
    service = _service(ttl=timedelta(minutes=15), min_interval=timedelta(0))
    issued = await service.request_login(ADDRESS)
    await service.logins.insert(
        replace(issued.token, expires_at=utcnow() - timedelta(seconds=1))
    )

    await service.request_login(ADDRESS)

    assert await service.logins.find_by_digest(issued.token.digest) is None


async def test_signup_closed_refuses_an_unknown_address() -> None:
    service = _service(signup_enabled=False)
    with pytest.raises(SignupClosedError):
        await service.request_login(ADDRESS)


async def test_signup_closed_still_lets_an_existing_account_in() -> None:
    accounts = MemoryAccountRepository()
    logins = MemoryLoginTokenRepository()
    open_service = AccountService(accounts=accounts, logins=logins)
    existing = await open_service.redeem(
        (await open_service.request_login(ADDRESS)).secret
    )
    assert existing is not None

    closed = AccountService(
        accounts=accounts,
        logins=logins,
        min_interval=timedelta(0),
        signup_enabled=False,
    )
    issued = await closed.request_login(ADDRESS)
    account = await closed.redeem(issued.secret)

    assert account is not None
    assert account.customer_id == existing.customer_id


async def test_redeeming_stamps_the_last_login() -> None:
    service = _service(min_interval=timedelta(0))
    created = await service.redeem((await service.request_login(ADDRESS)).secret)
    assert created is not None

    later = await service.redeem((await service.request_login(ADDRESS)).secret)

    assert later is not None
    assert later.last_login_at is not None
    assert created.last_login_at is not None
    assert later.last_login_at >= created.last_login_at


async def test_a_link_issued_before_signup_closed_cannot_create_an_account() -> None:
    """The window between issuing and redeeming is not a way in."""
    accounts = MemoryAccountRepository()
    logins = MemoryLoginTokenRepository()
    issued = await AccountService(accounts=accounts, logins=logins).request_login(
        ADDRESS
    )

    closed = AccountService(accounts=accounts, logins=logins, signup_enabled=False)

    assert await closed.redeem(issued.secret) is None


async def test_a_deleted_account_cannot_log_in_or_sign_up_again() -> None:
    service = _service(min_interval=timedelta(0))
    account = await service.redeem((await service.request_login(ADDRESS)).secret)
    assert account is not None

    await service.delete_account(account.customer_id)

    with pytest.raises(AccountDeletedError):
        await service.request_login(ADDRESS)


async def test_a_login_link_issued_just_before_deletion_is_refused() -> None:
    """A stale link must not resurrect a closed account."""
    service = _service(min_interval=timedelta(0))
    account = await service.redeem((await service.request_login(ADDRESS)).secret)
    assert account is not None

    issued = await service.request_login(ADDRESS)
    await service.delete_account(account.customer_id)

    assert await service.redeem(issued.secret) is None


async def test_deleting_signs_out_every_session() -> None:
    service = _service(min_interval=timedelta(0))
    account = await service.redeem((await service.request_login(ADDRESS)).secret)
    assert account is not None
    issued_at = utcnow()

    await service.delete_account(account.customer_id)

    assert not await service.session_is_current(account.customer_id, issued_at)


async def test_deletion_expires_after_the_retention_window() -> None:
    """Past the retention window the row is purged and the address is free again."""
    accounts = MemoryAccountRepository()
    logins = MemoryLoginTokenRepository()
    service = AccountService(
        accounts=accounts,
        logins=logins,
        min_interval=timedelta(0),
        delete_retention=timedelta(days=30),
    )
    original = await service.redeem((await service.request_login(ADDRESS)).secret)
    assert original is not None

    await service.delete_account(original.customer_id)
    # Backdate the deletion rather than the clock, like the expired-link tests.
    await accounts.mark_deleted(original.customer_id, utcnow() - timedelta(days=31))

    reissued = await service.request_login(ADDRESS)
    assert reissued.is_new_account
    recreated = await service.redeem(reissued.secret)

    assert recreated is not None
    assert recreated.customer_id != original.customer_id


async def test_a_link_whose_store_refuses_the_claim_is_not_redeemed() -> None:
    """Two clicks race in the store; the loser gets nothing."""
    accounts = MemoryAccountRepository()

    class NeverClaims(MemoryLoginTokenRepository):
        async def consume(self, token_id: object, at: object) -> bool:
            return False

    service = AccountService(accounts=accounts, logins=NeverClaims())
    issued = await service.request_login(ADDRESS)

    assert await service.redeem(issued.secret) is None
