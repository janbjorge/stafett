"""Opaque tenant fingerprint carried on every delivery (ADR 0034)."""

from __future__ import annotations

import hashlib
import hmac
import re

from stafett.adapters.http import TenantFingerprint
from stafett.adapters.http.fingerprint import FINGERPRINT_DOMAIN
from stafett.domain.jobs import TenantId

SECRET = "whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw"
OTHER_SECRET = "whsec_wJ8LaLaS2oIPZILPDPjwrTqrYKG8r9Q"
TENANT = TenantId("t1")
OTHER_TENANT = TenantId("t2")


def test_fingerprint_is_stable_across_calls_and_instances() -> None:
    one = TenantFingerprint.from_secret(SECRET)
    two = TenantFingerprint.from_secret(SECRET)
    assert one.for_tenant(TENANT) == one.for_tenant(TENANT)
    assert one.for_tenant(TENANT) == two.for_tenant(TENANT)


def test_distinct_tenants_get_distinct_fingerprints() -> None:
    fingerprinter = TenantFingerprint.from_secret(SECRET)
    assert fingerprinter.for_tenant(TENANT) != fingerprinter.for_tenant(OTHER_TENANT)


def test_the_secret_is_actually_mixed_in() -> None:
    """Otherwise the value would be a plain hash anyone could precompute."""
    ours = TenantFingerprint.from_secret(SECRET).for_tenant(TENANT)
    theirs = TenantFingerprint.from_secret(OTHER_SECRET).for_tenant(TENANT)
    assert ours != theirs


def test_fingerprint_is_sixteen_lowercase_hex_characters() -> None:
    value = TenantFingerprint.from_secret(SECRET).for_tenant(TENANT)
    assert re.fullmatch(r"[0-9a-f]{16}", value)


def test_matches_recomputes_and_compares() -> None:
    fingerprinter = TenantFingerprint.from_secret(SECRET)
    digest = fingerprinter.for_tenant(TENANT)
    assert fingerprinter.matches(digest, TENANT)
    assert not fingerprinter.matches(digest, OTHER_TENANT)
    assert not fingerprinter.matches("not-a-digest", TENANT)


def test_domain_separation_from_plain_hmac() -> None:
    """Sharing the signing secret is only safe with a distinct message space."""
    fingerprinter = TenantFingerprint.from_secret(SECRET)
    undomained = (
        hmac.new(SECRET.encode(), TENANT.encode(), hashlib.sha256).digest()[:8].hex()
    )
    assert fingerprinter.for_tenant(TENANT) != undomained
    assert FINGERPRINT_DOMAIN.endswith(b":")


def test_non_ascii_tenant_id_encodes() -> None:
    fingerprinter = TenantFingerprint.from_secret(SECRET)
    assert re.fullmatch(r"[0-9a-f]{16}", fingerprinter.for_tenant(TenantId("tenåt-æ")))
