"""Which forward headers a caller may set, and which Stafett owns (ADR 0005).

The API and the delivery loop both read these rules, so they cannot drift:

* **Reserved**: namespaces Stafett injects itself (Standard Webhooks signing,
  ADR 0003). A caller that could set these would forge signatures.
* **Denied**: headers that describe who originated a request. Stafett is a
  store-and-forward queue, not a proxy, so no client address could honestly
  ride in them, and a destination behind a trusted proxy would believe them.
"""

from __future__ import annotations

RESERVED_HEADER_PREFIXES = ("stafett-", "x-stafett-", "webhook-")

DENIED_HEADER_NAMES = frozenset(
    {
        "forwarded",
        "x-real-ip",
        "x-client-ip",
        "x-originating-ip",
        "x-cluster-client-ip",
        "cf-connecting-ip",
        "true-client-ip",
        "fastly-client-ip",
        # Overriding it would aim the destination's virtual-host routing and
        # cache keys somewhere else.
        "host",
        # Stafett's own User-Agent has to win: it names the sender.
        "user-agent",
    }
)

DENIED_HEADER_PREFIXES = ("x-forwarded-",)


def is_reserved(name: str) -> bool:
    return name.lower().startswith(RESERVED_HEADER_PREFIXES)


def is_denied(name: str) -> bool:
    lowered = name.lower()
    return lowered in DENIED_HEADER_NAMES or lowered.startswith(DENIED_HEADER_PREFIXES)


def forwardable(headers: dict[str, str]) -> dict[str, str]:
    """Drop anything the API would have refused.

    The API rejects these at enqueue; a queue row can also come from
    ``Queries.enqueue`` called directly, so delivery filters again.
    """
    return {
        name: value
        for name, value in headers.items()
        if not is_reserved(name) and not is_denied(name)
    }
