from __future__ import annotations

import pytest

from stafett_worker.headers import (
    forwardable,
    is_framing,
    is_valid_name,
    is_valid_value,
)


@pytest.mark.parametrize(
    "name",
    [
        "Content-Length",
        "transfer-encoding",
        "Connection",
        "keep-alive",
        "proxy-connection",
        "TE",
        "upgrade",
    ],
)
def test_framing(name: str) -> None:
    assert is_framing(name)


@pytest.mark.parametrize(
    "name",
    [
        "authorization",
        "user-agent",
        "host",
        "content-type",
        "x-forwarded-for",
        "webhook-signature",
        "stafett-anything",
    ],
)
def test_the_caller_owns_every_other_header(name: str) -> None:
    assert is_valid_name(name)
    assert not is_framing(name)


@pytest.mark.parametrize("name", ["", "bad name", "x:y", "naïve", "x\r\ny"])
def test_invalid_names(name: str) -> None:
    assert not is_valid_name(name)


@pytest.mark.parametrize("value", ["a\r\nx-injected: 1", "nul\x00", "café"])
def test_invalid_values(value: str) -> None:
    assert not is_valid_value(value)


@pytest.mark.parametrize("value", ["", "Bearer t", "v1,abc= v1,def=", "a\tb"])
def test_valid_values(value: str) -> None:
    assert is_valid_value(value)


def test_forwardable_lowercases_and_drops_what_http_cannot_carry() -> None:
    assert forwardable(
        {
            "Authorization": "a",
            "User-Agent": "mine",
            "webhook-signature": "v1,own",
            "Content-Length": "9",
            "bad name": "x",
            "x-note": "café",
        }
    ) == {"authorization": "a", "user-agent": "mine", "webhook-signature": "v1,own"}
