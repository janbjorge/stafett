"""Opaque per-tenant delivery fingerprint (ADR 0034).

A destination operator who wants Stafett traffic to stop needs a handle finer
than our IP range, and we need to turn an abuse report back into an account.
Both are served by a stable token that says nothing about the tenant itself:
``TenantId`` is ours to shape, and today it is a bare string, so publishing it
to arbitrary third parties would leak whatever it later becomes.

Keyed on the existing signing secret — no extra configuration — with a version
prefix that keeps this HMAC in a different domain from webhook signatures.
"""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass

from stafett.domain.jobs.models import TenantId

# Bump the suffix if the derivation changes; the old digests stay attributable
# because the prefix is part of the message.
FINGERPRINT_DOMAIN = b"stafett-tenant-v1:"
# 8 bytes. Collision risk is negligible at any tenant count we will ever host,
# and it stays short enough to eyeball in a log line.
FINGERPRINT_BYTES = 8


@dataclass(frozen=True, slots=True)
class TenantFingerprint:
    """Derive the ``stafett-tenant`` header value."""

    _key: bytes

    @classmethod
    def from_secret(cls, secret: str) -> TenantFingerprint:
        return cls(_key=secret.encode())

    def for_tenant(self, tenant_id: TenantId) -> str:
        digest = hmac.new(
            self._key,
            FINGERPRINT_DOMAIN + tenant_id.encode(),
            hashlib.sha256,
        ).digest()
        return digest[:FINGERPRINT_BYTES].hex()

    def matches(self, digest: str, tenant_id: TenantId) -> bool:
        """Abuse triage: the fingerprint is one-way, so recompute and compare."""
        return hmac.compare_digest(digest, self.for_tenant(tenant_id))
