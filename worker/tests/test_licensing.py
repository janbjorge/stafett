"""License verification is pinned: the token never picks its own key (ADR 0002)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging

import orjson
import pytest
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    PublicFormat,
)

from stafett_worker.licensing import (
    KEY_PREFIX,
    CustomerId,
    InvalidLicenseError,
    LicenseClaims,
    LicenseId,
    bundled_keys,
    verify_license,
)
from tests.conftest import Issuer


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def forged(header: dict[str, object], claims: dict[str, object], key: bytes) -> str:
    signing_input = f"{b64(orjson.dumps(header))}.{b64(orjson.dumps(claims))}"
    signature = hmac.new(key, signing_input.encode(), hashlib.sha256).digest()
    return f"{KEY_PREFIX}{signing_input}.{b64(signature)}"


def test_a_valid_key_yields_its_ids(issuer: Issuer) -> None:
    claims = verify_license(issuer.issue(), issuer.trusted)

    assert claims == LicenseClaims(LicenseId("license-1"), CustomerId("customer-1"))


def test_the_key_never_reaches_the_log(
    issuer: Issuer, caplog: pytest.LogCaptureFixture
) -> None:
    key = issuer.issue()
    with caplog.at_level(logging.DEBUG):
        verify_license(key, issuer.trusted)
        with pytest.raises(InvalidLicenseError) as rejected:
            verify_license(key + "x", issuer.trusted)

    token = key.removeprefix(KEY_PREFIX)
    assert all(token not in str(r.__dict__) for r in caplog.records)
    assert token not in str(rejected.value)


@pytest.mark.parametrize("key", [None, ""], ids=["unset", "empty"])
def test_a_missing_key_is_refused(issuer: Issuer, key: str | None) -> None:
    with pytest.raises(InvalidLicenseError, match="https://stafett.dev"):
        verify_license(key, issuer.trusted)


def test_a_key_without_the_prefix_is_refused(issuer: Issuer) -> None:
    with pytest.raises(InvalidLicenseError):
        verify_license(issuer.issue().removeprefix(KEY_PREFIX), issuer.trusted)


def test_alg_none_is_refused(issuer: Issuer) -> None:
    header = b64(orjson.dumps({"alg": "none", "typ": "JWT", "kid": issuer.kid}))
    claims = b64(orjson.dumps(issuer.claims()))

    with pytest.raises(InvalidLicenseError):
        verify_license(f"{KEY_PREFIX}{header}.{claims}.", issuer.trusted)


def test_hs256_signed_with_the_public_key_is_refused(issuer: Issuer) -> None:
    # The classic confusion: the attacker knows the public key, so if the
    # header could pick HMAC, the public key would sign as a secret.
    public = issuer.private_key.public_key()
    for key_bytes in (
        public.public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo),
        public.public_bytes(Encoding.Raw, PublicFormat.Raw),
    ):
        token = forged(
            {"alg": "HS256", "typ": "JWT", "kid": issuer.kid},
            issuer.claims(),
            key_bytes,
        )
        with pytest.raises(InvalidLicenseError):
            verify_license(token, issuer.trusted)


def test_an_unknown_kid_is_refused(issuer: Issuer) -> None:
    other = Issuer()
    other.kid = "rotated-out"

    with pytest.raises(InvalidLicenseError, match="not signed by stafett.dev"):
        verify_license(other.issue(), issuer.trusted)


def test_a_known_kid_with_another_signer_is_refused(issuer: Issuer) -> None:
    with pytest.raises(InvalidLicenseError):
        verify_license(Issuer().issue(), issuer.trusted)


@pytest.mark.parametrize(
    ("claim", "value"),
    [("aud", "someone-else"), ("iss", "https://evil.example")],
)
def test_a_wrong_audience_or_issuer_is_refused(
    issuer: Issuer, claim: str, value: str
) -> None:
    with pytest.raises(InvalidLicenseError):
        verify_license(issuer.issue({**issuer.claims(), claim: value}), issuer.trusted)


@pytest.mark.parametrize("claim", ["iss", "aud", "sub", "jti", "iat"])
def test_a_missing_claim_is_refused(issuer: Issuer, claim: str) -> None:
    claims = {k: v for k, v in issuer.claims().items() if k != claim}

    with pytest.raises(InvalidLicenseError):
        verify_license(issuer.issue(claims), issuer.trusted)


def test_a_tampered_payload_is_refused(issuer: Issuer) -> None:
    header, _, signature = issuer.issue().split(".")
    claims = b64(orjson.dumps({**issuer.claims(), "sub": "customer-2"}))

    with pytest.raises(InvalidLicenseError):
        verify_license(f"{header}.{claims}.{signature}", issuer.trusted)


def test_the_bundled_keys_are_ed25519() -> None:
    # Loads every shipped .pem, so a wrong key type fails here, not at boot.
    assert isinstance(bundled_keys(), dict)
