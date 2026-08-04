"""Reject callback URLs that would let delivery reach private networks.

Enqueue-time checks stop obvious SSRF; delivery-time re-checks catch DNS
rebinding between accept and POST. HTTPS is required; userinfo is refused so
credentials never ride in the URL we store or call.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable, Sequence
from urllib.parse import urlparse

from stafett.domain.jobs.errors import UnsafeCallbackUrlError

ResolveIps = Callable[[str], Awaitable[Sequence[str]]]

_BLOCKED_HOSTS = frozenset(
    {
        "localhost",
        "metadata",
        "metadata.google.internal",
    }
)

_BLOCKED_SUFFIXES = (
    ".localhost",
    ".local",
    ".internal",
)


async def assert_safe_callback_url(
    url: str,
    *,
    resolve: ResolveIps | None = None,
) -> str:
    """Return ``url`` when it is safe to call, else raise ``UnsafeCallbackUrlError``."""
    parsed = urlparse(url)
    if parsed.scheme != "https":
        raise UnsafeCallbackUrlError("callback URL must use https")
    if parsed.username is not None or parsed.password is not None:
        raise UnsafeCallbackUrlError("callback URL must not include credentials")
    host = parsed.hostname
    if host is None or host == "":
        raise UnsafeCallbackUrlError("callback URL host is missing")

    if _hostname_blocked(host):
        raise UnsafeCallbackUrlError("callback URL targets a private or unsafe host")

    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None

    if literal is not None:
        if _ip_blocked(literal):
            raise UnsafeCallbackUrlError(
                "callback URL targets a private or unsafe network"
            )
        return url

    resolver = resolve or _resolve_ips
    try:
        addresses = await resolver(host)
    except OSError as exc:
        raise UnsafeCallbackUrlError("callback URL host could not be resolved") from exc

    if not addresses:
        raise UnsafeCallbackUrlError("callback URL host could not be resolved")

    for address in addresses:
        try:
            ip = ipaddress.ip_address(address)
        except ValueError as exc:
            raise UnsafeCallbackUrlError(
                "callback URL resolved to an invalid address"
            ) from exc
        if _ip_blocked(ip):
            raise UnsafeCallbackUrlError(
                "callback URL targets a private or unsafe network"
            )
    return url


def _hostname_blocked(host: str) -> bool:
    normalized = host.lower().rstrip(".")
    if normalized in _BLOCKED_HOSTS:
        return True
    return any(normalized.endswith(suffix) for suffix in _BLOCKED_SUFFIXES)


def _ip_blocked(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return bool(
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


async def _resolve_ips(host: str) -> Sequence[str]:
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(
        host,
        None,
        family=socket.AF_UNSPEC,
        type=socket.SOCK_STREAM,
    )
    addresses: list[str] = []
    for info in infos:
        address = info[4][0]
        if isinstance(address, str):
            addresses.append(address)
    return addresses
