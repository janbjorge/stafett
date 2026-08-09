"""Customer accounts and passwordless (magic-link) login.

An account is an email address that owns exactly one tenant. Signing up and
signing in are the same act: an address is given a single-use link, and
redeeming it either logs the existing account in or mints a tenant for a new
one. Nothing is created before the link is redeemed, so an unverified address
can never own a tenant.

Only the SHA-256 digest of a login secret is stored, like an API token: a
leaked table yields nothing that can be redeemed. The secret exists in the
email and nowhere else.

The operator password (ADR 0022) is unaffected — it remains the internal staff
way in, and works when no email provider is configured.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import NewType, Protocol
from uuid import UUID, uuid4

from stafett.domain.auth import digest_secret
from stafett.domain.email import EmailAddress
from stafett.domain.jobs.models import TenantId, new_tenant_id, utcnow

AccountId = NewType("AccountId", UUID)
LoginTokenId = NewType("LoginTokenId", UUID)

# Prefixed like an API token so the two are never confused in a support
# conversation, and so a leaked-credential scanner can pattern-match both.
LOGIN_SECRET_PREFIX = "stl_"
LOGIN_SECRET_ENTROPY_BYTES = 32

# Long enough to survive a slow mail hop and a distracted human, short enough
# that a link left in an inbox stops working the same afternoon.
DEFAULT_LOGIN_TTL = timedelta(minutes=15)

# One link per address per minute. This is anti-nuisance, not anti-abuse: it
# stops a form-mashing human and an accidental double submit from mailing
# somebody repeatedly. Volume abuse is the provider's rate limit and the
# request-size middleware's problem.
DEFAULT_LOGIN_INTERVAL = timedelta(minutes=1)

# How long a self-service delete stays soft before the account row is purged
# for good. Long enough that deleting and immediately signing up again cannot
# be used to cycle the free plan's monthly allowance (ADR 0039): for 30 days
# the email is simply locked out, with its tenant_id and billing history
# untouched. Only after that window does the row disappear and the address
# become free to sign up fresh.
ACCOUNT_DELETE_RETENTION = timedelta(days=30)


def new_account_id() -> AccountId:
    return AccountId(uuid4())


def new_login_token_id() -> LoginTokenId:
    return LoginTokenId(uuid4())


@dataclass(frozen=True, slots=True)
class Account:
    id: AccountId
    email: EmailAddress
    tenant_id: TenantId
    created_at: datetime
    last_login_at: datetime | None = None
    # Sessions issued at or before this instant are dead. ``None`` means the
    # account has never signed out everywhere. This is what makes a signed
    # cookie revocable without a server-side session store.
    sessions_valid_from: datetime | None = None
    # Set by a self-service delete. The row, its ``tenant_id``, and everything
    # billed against that tenant are kept rather than removed: deleting the row
    # outright would let the same address sign up again and mint a fresh
    # tenant with a fresh free-plan allowance, resetting usage that must not
    # reset (ADR 0039). A deleted account can never log in or sign up again.
    deleted_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class LoginToken:
    id: LoginTokenId
    email: EmailAddress
    digest: bytes
    created_at: datetime
    expires_at: datetime
    consumed_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class IssuedLogin:
    """A freshly minted link secret, for the caller to put in an email.

    ``is_new_account`` only changes the wording of that email. It is safe to
    know here and unsafe to show anywhere else: the page shown to whoever
    submitted the form must look identical either way, or it answers "does this
    address have an account?" for anyone who asks.
    """

    token: LoginToken
    secret: str
    is_new_account: bool


class LoginThrottledError(Exception):
    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__("a login link was already sent to that address")
        self.retry_after_seconds = retry_after_seconds


class SignupClosedError(Exception):
    pass


class AccountDeletedError(Exception):
    """Raised for a deleted account's email, on both login and sign-up.

    Swallowed into the same neutral "check your inbox" response as
    ``LoginThrottledError`` and ``SignupClosedError``: a distinct page here
    would answer "was this address ever an account?" for anyone who asks.
    """


class AccountRepository(Protocol):
    async def find_by_email(self, email: EmailAddress) -> Account | None: ...

    async def ensure(self, account: Account) -> Account: ...

    async def touch_login(self, account_id: AccountId, at: datetime) -> None: ...

    async def sessions_valid_from(self, tenant_id: TenantId) -> datetime | None: ...

    async def invalidate_sessions(self, tenant_id: TenantId, at: datetime) -> None: ...

    async def mark_deleted(self, tenant_id: TenantId, at: datetime) -> None: ...

    async def purge_deleted_before(self, cutoff: datetime) -> None: ...


class LoginTokenRepository(Protocol):
    async def insert(self, token: LoginToken) -> None: ...

    async def find_by_digest(self, digest: bytes) -> LoginToken | None: ...

    async def consume(self, token_id: LoginTokenId, at: datetime) -> bool: ...

    async def last_issued_at(self, email: EmailAddress) -> datetime | None: ...

    async def delete_expired(self, cutoff: datetime) -> None: ...


@dataclass(frozen=True, slots=True)
class AccountService:
    accounts: AccountRepository
    logins: LoginTokenRepository
    ttl: timedelta = DEFAULT_LOGIN_TTL
    min_interval: timedelta = DEFAULT_LOGIN_INTERVAL
    signup_enabled: bool = True
    delete_retention: timedelta = ACCOUNT_DELETE_RETENTION

    async def request_login(self, email: EmailAddress) -> IssuedLogin:
        """Mint a link secret for ``email``.

        Raises ``LoginThrottledError`` if one was just issued,
        ``SignupClosedError`` for an unknown address when sign-up is off, and
        ``AccountDeletedError`` for an address still inside its post-delete
        retention window. All three are for the caller to swallow into the
        same neutral response.
        """
        now = utcnow()
        # Opportunistic hygiene, like the login-token sweep below: run before
        # the lookup so an address whose retention window just lapsed is
        # already gone from the table and reads as brand new, not deleted.
        await self.accounts.purge_deleted_before(now - self.delete_retention)

        account = await self.accounts.find_by_email(email)
        if account is None and not self.signup_enabled:
            raise SignupClosedError()
        if account is not None and account.deleted_at is not None:
            raise AccountDeletedError()

        last_issued = await self.logins.last_issued_at(email)
        if last_issued is not None and now - last_issued < self.min_interval:
            remaining = self.min_interval - (now - last_issued)
            raise LoginThrottledError(max(1, int(remaining.total_seconds())))

        # Opportunistic hygiene on an indexed column, so dead links do not
        # accumulate forever without a scheduled job to sweep them.
        await self.logins.delete_expired(now)

        secret = LOGIN_SECRET_PREFIX + secrets.token_urlsafe(LOGIN_SECRET_ENTROPY_BYTES)
        token = LoginToken(
            id=new_login_token_id(),
            email=email,
            digest=digest_secret(secret),
            created_at=now,
            expires_at=now + self.ttl,
        )
        await self.logins.insert(token)
        return IssuedLogin(token=token, secret=secret, is_new_account=account is None)

    async def session_is_current(
        self, tenant_id: TenantId, issued_at: datetime
    ) -> bool:
        """Whether a session minted at ``issued_at`` is still honoured.

        The comparison is ``<=`` rather than ``<`` on purpose: the claim has
        one-second resolution, so a session issued in the same second as a
        sign-out would otherwise survive it — which is exactly the second that
        matters when somebody signs out because they think they were phished.
        """
        cutoff = await self.accounts.sessions_valid_from(tenant_id)
        return cutoff is None or issued_at > cutoff

    async def sign_out_everywhere(self, tenant_id: TenantId) -> None:
        await self.accounts.invalidate_sessions(tenant_id, utcnow())

    async def redeem(self, secret: str) -> Account | None:
        """Consume a link secret and return the account it logs in.

        ``None`` covers every failure — unknown, expired, already used — because
        the page that reports it says the same thing for all of them.
        """
        if not secret.startswith(LOGIN_SECRET_PREFIX):
            return None

        token = await self.logins.find_by_digest(digest_secret(secret))
        if token is None or token.consumed_at is not None:
            return None

        now = utcnow()
        if token.expires_at <= now:
            return None

        # Single use is decided by the store, not by the check above: two
        # clicks on the same link race here, and only one of them may win.
        if not await self.logins.consume(token.id, now):
            return None

        account = await self.accounts.find_by_email(token.email)
        if account is not None:
            if account.deleted_at is not None:
                # Deleted between issuing the link and redeeming it; a stale
                # link must not resurrect a closed account.
                return None
            await self.accounts.touch_login(account.id, now)
            return account

        if not self.signup_enabled:
            # Sign-up closed between issuing the link and redeeming it.
            return None

        # First successful login is the sign-up. ``ensure`` returns the stored
        # row, so two links redeemed at once still yield one tenant.
        return await self.accounts.ensure(
            Account(
                id=new_account_id(),
                email=token.email,
                tenant_id=new_tenant_id(),
                created_at=now,
                last_login_at=now,
            )
        )

    async def impersonate(self, email: EmailAddress) -> Account:
        """Log in as ``email`` without a link, minting the account if new.

        Staff-only dev shortcut for a deployment with no email provider: skips
        the ``request_login``/``redeem`` token round trip entirely. The caller
        is responsible for checking that the session is staff before calling
        this — there is no credential here, just an address.
        """
        now = utcnow()
        account = await self.accounts.find_by_email(email)
        if account is not None:
            if account.deleted_at is not None:
                raise AccountDeletedError()
            await self.accounts.touch_login(account.id, now)
            return account

        return await self.accounts.ensure(
            Account(
                id=new_account_id(),
                email=email,
                tenant_id=new_tenant_id(),
                created_at=now,
                last_login_at=now,
            )
        )

    async def delete_account(self, tenant_id: TenantId) -> None:
        """Deactivate the account behind ``tenant_id`` (a light delete).

        Kills every session and permanently blocks the email from logging in
        or signing up again. The account row, its ``tenant_id``, and every
        billing counter keyed on it are left in place on purpose — see
        ``Account.deleted_at``.
        """
        now = utcnow()
        await self.accounts.invalidate_sessions(tenant_id, now)
        await self.accounts.mark_deleted(tenant_id, now)
