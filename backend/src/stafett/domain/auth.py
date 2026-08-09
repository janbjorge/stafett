"""Pure authentication types and API-token service.

A token secret is shown to the operator exactly once, at creation. Only its
SHA-256 digest is persisted, so the stored form cannot be replayed against the
API and a leaked table yields no usable credentials. ``prefix`` exists solely so
the dashboard can show a recognisable masked fragment.
"""

from __future__ import annotations

import hashlib
import secrets
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import NewType, Protocol
from uuid import UUID, uuid4

from stafett.domain.jobs.models import TenantId, utcnow

ApiTokenId = NewType("ApiTokenId", UUID)

# Secrets are prefixed so they are recognisable in a support conversation and
# greppable in a leaked-credential scan.
TOKEN_PREFIX = "stf_"
# 32 bytes of urlsafe randomness; well beyond guessing range.
TOKEN_ENTROPY_BYTES = 32
# How much of the secret is retained for display, e.g. ``stf_9f24a0e7``.
DISPLAY_PREFIX_LENGTH = 12
MAX_TOKEN_NAME_LENGTH = 80


def new_api_token_id() -> ApiTokenId:
    return ApiTokenId(uuid4())


@dataclass(frozen=True, slots=True)
class ApiToken:
    id: ApiTokenId
    tenant_id: TenantId
    name: str
    prefix: str
    digest: bytes
    created_at: datetime
    revoked_at: datetime | None = None
    last_used_at: datetime | None = None

    @property
    def masked(self) -> str:
        return f"{self.prefix}…"


@dataclass(frozen=True, slots=True)
class CreatedApiToken:
    token: ApiToken
    secret: str


class ApiTokenRepository(Protocol):
    async def insert(self, token: ApiToken) -> None: ...

    async def list_active(self, tenant_id: TenantId) -> Sequence[ApiToken]: ...

    async def find_active(self, digest: bytes) -> ApiToken | None: ...

    async def revoke(
        self, tenant_id: TenantId, token_id: ApiTokenId, revoked_at: datetime
    ) -> bool: ...

    async def touch(self, token_id: ApiTokenId, used_at: datetime) -> None: ...


def digest_secret(secret: str) -> bytes:
    return hashlib.sha256(secret.encode()).digest()


@dataclass(frozen=True, slots=True)
class ApiTokenService:
    repository: ApiTokenRepository

    async def create(self, tenant_id: TenantId, name: str) -> CreatedApiToken:
        cleaned = name.strip()
        if not 1 <= len(cleaned) <= MAX_TOKEN_NAME_LENGTH:
            raise ValueError(
                f"token name must contain 1 to {MAX_TOKEN_NAME_LENGTH} characters"
            )

        secret = TOKEN_PREFIX + secrets.token_urlsafe(TOKEN_ENTROPY_BYTES)
        token = ApiToken(
            id=new_api_token_id(),
            tenant_id=tenant_id,
            name=cleaned,
            prefix=secret[:DISPLAY_PREFIX_LENGTH],
            digest=digest_secret(secret),
            created_at=utcnow(),
        )
        await self.repository.insert(token)
        return CreatedApiToken(token=token, secret=secret)

    async def authenticate(self, secret: str) -> TenantId | None:
        """Resolve a bearer secret to its tenant, or ``None`` if unusable.

        Revoked tokens are excluded by the repository, so revocation takes
        effect on the next request.
        """
        if not secret.startswith(TOKEN_PREFIX):
            return None

        digest = digest_secret(secret)
        token = await self.repository.find_active(digest)
        if token is None:
            return None
        # The lookup is already keyed by digest; this compares in constant time
        # so a mismatch cannot be distinguished by timing.
        if not secrets.compare_digest(token.digest, digest):
            return None

        await self.repository.touch(token.id, utcnow())
        return token.tenant_id

    async def list_active(self, tenant_id: TenantId) -> Sequence[ApiToken]:
        return await self.repository.list_active(tenant_id)

    async def revoke(self, tenant_id: TenantId, token_id: ApiTokenId) -> bool:
        return await self.repository.revoke(tenant_id, token_id, utcnow())

    async def revoke_all(self, tenant_id: TenantId) -> None:
        for token in await self.repository.list_active(tenant_id):
            await self.repository.revoke(tenant_id, token.id, utcnow())
