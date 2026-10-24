from __future__ import annotations

import pytest

from stafett_worker.headers import forwardable, is_denied, is_reserved


@pytest.mark.parametrize(
    "name", ["webhook-signature", "Webhook-Id", "stafett-anything", "X-Stafett-Hop"]
)
def test_reserved(name: str) -> None:
    assert is_reserved(name)


@pytest.mark.parametrize(
    "name", ["X-Forwarded-For", "x-forwarded-host", "Forwarded", "host", "User-Agent"]
)
def test_denied(name: str) -> None:
    assert is_denied(name)


@pytest.mark.parametrize("name", ["authorization", "x-source", "idempotency-key"])
def test_ordinary_headers_pass(name: str) -> None:
    assert not is_reserved(name)
    assert not is_denied(name)


def test_forwardable_drops_reserved_and_denied() -> None:
    assert forwardable(
        {"authorization": "a", "webhook-id": "forged", "x-forwarded-for": "1.2.3.4"}
    ) == {"authorization": "a"}
