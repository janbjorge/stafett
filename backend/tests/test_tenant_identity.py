"""Tenant ids are minted opaque, because deliveries publish them (ADR 0035)."""

from __future__ import annotations

import re

from stafett.domain.jobs.models import (
    DEFAULT_TENANT_ID,
    TENANT_ID_PATTERN,
    is_public_tenant_id,
    new_tenant_id,
)


def test_minted_ids_are_prefixed_lowercase_hex() -> None:
    assert re.fullmatch(r"ten_[0-9a-f]{12}", new_tenant_id())


def test_minted_ids_are_distinct() -> None:
    assert len({new_tenant_id() for _ in range(100)}) == 100


def test_the_pre_alpha_default_is_shaped_like_a_minted_id() -> None:
    """Nothing downstream should need a special case for it."""
    assert TENANT_ID_PATTERN.match(DEFAULT_TENANT_ID)


def test_account_identifiers_are_not_public_tenant_ids() -> None:
    """The whole point: what ships to a destination cannot be an account name."""
    assert not is_public_tenant_id("acme-corp")
    assert not is_public_tenant_id("jb@pio.com")
    assert not is_public_tenant_id("default")
    assert not is_public_tenant_id("ten_NOTHEX000000")
    assert is_public_tenant_id(new_tenant_id())
