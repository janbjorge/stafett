"""API-token creation, authentication, and revocation."""

from __future__ import annotations

import hashlib

import pytest

from stafett.adapters.persistence.tokens import MemoryApiTokenRepository
from stafett.domain.auth import (
    MAX_TOKEN_NAME_LENGTH,
    TOKEN_PREFIX,
    ApiTokenService,
    new_api_token_id,
)
from stafett.domain.jobs.models import DEFAULT_TENANT_ID, TenantId

TENANT = DEFAULT_TENANT_ID
OTHER_TENANT = TenantId("other")


@pytest.fixture
def service() -> ApiTokenService:
    return ApiTokenService(MemoryApiTokenRepository())


async def test_created_secret_is_prefixed_and_never_stored_verbatim(
    service: ApiTokenService,
) -> None:
    created = await service.create(TENANT, "ci-deploy")

    assert created.secret.startswith(TOKEN_PREFIX)
    # Only the digest is retained, so a leaked store yields no usable credential.
    assert created.token.digest == hashlib.sha256(created.secret.encode()).digest()
    assert created.secret not in repr(created.token)
    assert created.token.prefix in created.secret


async def test_authenticate_resolves_the_owning_tenant(
    service: ApiTokenService,
) -> None:
    created = await service.create(TENANT, "ci-deploy")
    assert await service.authenticate(created.secret) == TENANT


async def test_authenticate_rejects_unknown_and_malformed_secrets(
    service: ApiTokenService,
) -> None:
    await service.create(TENANT, "ci-deploy")

    assert await service.authenticate(f"{TOKEN_PREFIX}not-a-real-token") is None
    # A secret without the prefix is rejected before any lookup happens.
    assert await service.authenticate("bearer-ish-nonsense") is None
    assert await service.authenticate("") is None


async def test_revoked_token_stops_authenticating(
    service: ApiTokenService,
) -> None:
    created = await service.create(TENANT, "ci-deploy")

    assert await service.revoke(TENANT, created.token.id) is True
    assert await service.authenticate(created.secret) is None
    # Revoking twice is not an error, it just changes nothing.
    assert await service.revoke(TENANT, created.token.id) is False


async def test_revoke_is_scoped_to_the_owning_tenant(
    service: ApiTokenService,
) -> None:
    created = await service.create(TENANT, "ci-deploy")

    assert await service.revoke(OTHER_TENANT, created.token.id) is False
    assert await service.authenticate(created.secret) == TENANT


async def test_revoke_of_unknown_token_is_false(service: ApiTokenService) -> None:
    assert await service.revoke(TENANT, new_api_token_id()) is False


async def test_revoke_all_clears_every_active_token_for_the_tenant(
    service: ApiTokenService,
) -> None:
    first = await service.create(TENANT, "first")
    second = await service.create(TENANT, "second")
    elsewhere = await service.create(OTHER_TENANT, "elsewhere")

    await service.revoke_all(TENANT)

    assert await service.list_active(TENANT) == []
    assert await service.authenticate(first.secret) is None
    assert await service.authenticate(second.secret) is None
    # Scoped to the tenant, like every other token operation.
    assert await service.authenticate(elsewhere.secret) == OTHER_TENANT


async def test_listing_is_tenant_scoped_and_excludes_revoked(
    service: ApiTokenService,
) -> None:
    keep = await service.create(TENANT, "keep")
    drop = await service.create(TENANT, "drop")
    await service.create(OTHER_TENANT, "elsewhere")
    await service.revoke(TENANT, drop.token.id)

    listed = await service.list_active(TENANT)
    assert [token.name for token in listed] == [keep.token.name]


async def test_last_used_is_stamped_on_authentication(
    service: ApiTokenService,
) -> None:
    created = await service.create(TENANT, "ci-deploy")
    assert created.token.last_used_at is None

    await service.authenticate(created.secret)

    listed = await service.list_active(TENANT)
    assert listed[0].last_used_at is not None


@pytest.mark.parametrize("name", ["", "   ", "x" * (MAX_TOKEN_NAME_LENGTH + 1)])
async def test_token_name_bounds_are_enforced(
    service: ApiTokenService, name: str
) -> None:
    with pytest.raises(ValueError, match="1 to 80 characters"):
        await service.create(TENANT, name)


async def test_token_name_is_trimmed(service: ApiTokenService) -> None:
    created = await service.create(TENANT, "  ci-deploy  ")
    assert created.token.name == "ci-deploy"


async def test_secrets_are_unique_across_creations(
    service: ApiTokenService,
) -> None:
    secrets_seen = {
        (await service.create(TENANT, f"token-{index}")).secret for index in range(25)
    }
    assert len(secrets_seen) == 25


async def test_masked_form_hides_the_remainder_of_the_secret(
    service: ApiTokenService,
) -> None:
    created = await service.create(TENANT, "ci-deploy")
    masked = created.token.masked

    assert masked.endswith("…")
    assert created.secret not in masked
    assert len(masked) < len(created.secret)
