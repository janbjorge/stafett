"""Which forward headers a caller may set (ADR 0005).

The caller owns its headers, the signing ones included. Only two kinds are
refused, because HTTP itself cannot carry them:

* **Framing**: hop-by-hop headers and ``content-length``. The HTTP client
  frames each request from the body it sends, so a stored value would
  contradict it.
* **Malformed**: a name that is not an RFC 9110 token, or a value with
  anything but visible ASCII, space, and tab. A CR or LF would split the
  request.

The API and the delivery loop both read these rules, so they cannot drift.
"""

from __future__ import annotations

import re

FRAMING_HEADER_NAMES = frozenset(
    {
        "connection",
        "content-length",
        "keep-alive",
        "proxy-connection",
        "te",
        "transfer-encoding",
        "upgrade",
    }
)

_TOKEN = re.compile(r"[!#$%&'*+\-.^_`|~0-9A-Za-z]+")
_VALUE = re.compile(r"[\t\x20-\x7e]*")


def is_framing(name: str) -> bool:
    return name.lower() in FRAMING_HEADER_NAMES


def is_valid_name(name: str) -> bool:
    return _TOKEN.fullmatch(name) is not None


def is_valid_value(value: str) -> bool:
    return _VALUE.fullmatch(value) is not None


def forwardable(headers: dict[str, str]) -> dict[str, str]:
    """The headers a delivery sends, names lower-cased.

    The API rejects the rest at enqueue; a queue row can also come from
    ``Queries.enqueue`` called directly, so delivery filters again.
    """
    return {
        name.lower(): value
        for name, value in headers.items()
        if is_valid_name(name) and not is_framing(name) and is_valid_value(value)
    }
