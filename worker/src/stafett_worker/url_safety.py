"""Refuse destinations on private networks, when the operator asks for it.

Off by default: self-hosted users deliver to internal services (ADR 0001).
With ``STAFETT_BLOCK_PRIVATE_URLS=true`` the delivery loop checks every
attempt, after DNS resolves, so a host that rebinds to a private address
between enqueue and delivery is still refused.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable, Sequence
from urllib.parse import urlparse

ResolveIps = Callable[[str], Awaitable[Sequence[str]]]

_BLOCKED_HOSTS = frozenset({"localhost", "metadata", "metadata.google.internal"})
_BLOCKED_SUFFIXES = (".localhost", ".local", ".internal")


class UnsafeUrlError(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


async def assert_public_url(url: str, *, resolve: ResolveIps | None = None) -> None:
    host = urlparse(url).hostname
    if not host:
        raise UnsafeUrlError("url host is missing")
    normalized = host.lower().rstrip(".")
    if normalized in _BLOCKED_HOSTS or normalized.endswith(_BLOCKED_SUFFIXES):
        raise UnsafeUrlError("url targets a private or unsafe host")

    try:
        addresses: Sequence[str] = [str(ipaddress.ip_address(host))]
    except ValueError:
        try:
            addresses = await (resolve or _resolve_ips)(host)
        except OSError as exc:
            raise UnsafeUrlError("url host could not be resolved") from exc
    if not addresses:
        raise UnsafeUrlError("url host could not be resolved")

    for address in addresses:
        try:
            ip = ipaddress.ip_address(address)
        except ValueError as exc:
            raise UnsafeUrlError("url resolved to an invalid address") from exc
        if _ip_blocked(ip):
            raise UnsafeUrlError("url targets a private or unsafe network")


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
    infos = await asyncio.get_running_loop().getaddrinfo(
        host, None, family=socket.AF_UNSPEC, type=socket.SOCK_STREAM
    )
    return [info[4][0] for info in infos if isinstance(info[4][0], str)]
