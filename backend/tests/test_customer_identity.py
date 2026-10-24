"""Customer ids are minted opaque: a license key carries one as `sub` (ADR 0002)."""

from __future__ import annotations

import re

from stafett.domain.customers import (
    CUSTOMER_ID_PATTERN,
    DEFAULT_CUSTOMER_ID,
    is_public_customer_id,
    new_customer_id,
)


def test_minted_ids_are_prefixed_lowercase_hex() -> None:
    assert re.fullmatch(r"cus_[0-9a-f]{12}", new_customer_id())


def test_minted_ids_are_distinct() -> None:
    assert len({new_customer_id() for _ in range(100)}) == 100


def test_the_pre_alpha_default_is_shaped_like_a_minted_id() -> None:
    """Nothing downstream should need a special case for it."""
    assert CUSTOMER_ID_PATTERN.match(DEFAULT_CUSTOMER_ID)


def test_account_identifiers_are_not_public_customer_ids() -> None:
    """The whole point: what ships to a destination cannot be an account name."""
    assert not is_public_customer_id("acme-corp")
    assert not is_public_customer_id("jb@pio.com")
    assert not is_public_customer_id("default")
    assert not is_public_customer_id("cus_NOTHEX000000")
    assert is_public_customer_id(new_customer_id())
