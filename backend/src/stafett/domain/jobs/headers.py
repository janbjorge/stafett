"""Which forward headers a caller may set, and which Stafett owns (ADR 0034).

Two separate rules live here so they cannot drift apart:

* **Reserved** — namespaces Stafett injects itself (hop counting per ADR 0032,
  Standard Webhooks signing per ADR 0016, tenant attribution per ADR 0034). A
  caller that could set these would forge chain depth, signatures, or the
  identity we hand to a destination operator.
* **Denied** — headers that describe who originated a request. Stafett is a
  store-and-forward queue, not a proxy: there is no client whose address these
  could honestly carry, and a destination behind a trusted proxy parses them
  for rate limiting, geo, audit logs and IP allowlists. Forwarding a
  caller-supplied value would hand every tenant a client-IP spoofing primitive
  pointed at a third party.

No "x-" prefix on our own names: RFC 6648 deprecated it, and Standard Webhooks
/ Stripe / Svix all ship bare names.
"""

from __future__ import annotations

# Namespaces Stafett injects on every delivery.
RESERVED_HEADER_PREFIXES = ("stafett-", "x-stafett-", "webhook-")

# Origin-describing headers, exact names (lowercase).
DENIED_HEADER_NAMES = frozenset(
    {
        # RFC 7239 and its de-facto predecessors.
        "forwarded",
        "x-real-ip",
        "x-client-ip",
        "x-originating-ip",
        "x-cluster-client-ip",
        # CDN-specific spellings that origins commonly trust.
        "cf-connecting-ip",
        "true-client-ip",
        "fastly-client-ip",
        # Not an origin header, but overriding it lets a caller aim the
        # destination's virtual-host routing and cache keys somewhere else.
        "host",
        # Stafett's own User-Agent has to win: it is how a destination
        # operator finds out who to complain to (ADR 0034).
        "user-agent",
    }
)

# ``x-forwarded-for`` and friends: -for, -host, -proto, -port, -server, plus
# whatever else a given proxy invents.
DENIED_HEADER_PREFIXES = ("x-forwarded-",)


def is_reserved(name: str) -> bool:
    return name.lower().startswith(RESERVED_HEADER_PREFIXES)


def is_denied(name: str) -> bool:
    lowered = name.lower()
    return lowered in DENIED_HEADER_NAMES or lowered.startswith(DENIED_HEADER_PREFIXES)


def strip_denied(headers: dict[str, str]) -> dict[str, str]:
    """Drop denied headers from an already-stored header map.

    The enqueue boundary rejects these outright, so this only matters for rows
    written before ADR 0034 or by some future non-API path. Delivery is the
    last place to catch them, and a queued spoof is still a spoof.
    """
    return {name: value for name, value in headers.items() if not is_denied(name)}
