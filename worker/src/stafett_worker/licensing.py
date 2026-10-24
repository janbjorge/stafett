"""License keys: a JWT signed EdDSA, verified offline at startup (ADR 0002).

The ``alg`` header never chooses anything. The algorithm is pinned, and the
public key comes from the set shipped in this package, selected by ``kid``.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from importlib.resources import files
from typing import NewType

import jwt
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import load_pem_public_key

_log = logging.getLogger(__name__)

KEY_PREFIX = "stk_"
ISSUER = "https://stafett.dev"
AUDIENCE = "stafett-worker"
REQUIRED_CLAIMS = ["iss", "aud", "sub", "jti", "iat"]
GET_A_KEY = "get a key at https://stafett.dev"

LicenseId = NewType("LicenseId", str)
CustomerId = NewType("CustomerId", str)
TrustedKeys = Mapping[str, Ed25519PublicKey]


@dataclass(frozen=True, slots=True)
class LicenseClaims:
    license_id: LicenseId
    customer_id: CustomerId


class InvalidLicenseError(Exception):
    """Carries the reason only: the key itself must never reach a log."""

    def __init__(self, reason: str) -> None:
        super().__init__(f"{reason}; {GET_A_KEY}")
        self.reason = reason


def bundled_keys() -> dict[str, Ed25519PublicKey]:
    """Public keys shipped in the image, by ``kid`` (the file stem).

    Rotating our signing key ships a new image that trusts both. Nothing in
    the environment can add a key, or anyone could mint their own license.
    """
    keys: dict[str, Ed25519PublicKey] = {}
    for entry in files("stafett_worker").joinpath("keys").iterdir():
        if not entry.name.endswith(".pem"):
            continue
        key = load_pem_public_key(entry.read_bytes())
        if not isinstance(key, Ed25519PublicKey):
            raise TypeError(f"bundled key {entry.name} is not Ed25519")
        keys[entry.name.removesuffix(".pem")] = key
    return keys


def verify_license(key: str | None, trusted: TrustedKeys) -> LicenseClaims:
    if not key:
        raise InvalidLicenseError("STAFETT_LICENSE_KEY is not set")
    if not key.startswith(KEY_PREFIX):
        raise InvalidLicenseError(f"a license key starts with {KEY_PREFIX}")
    token = key.removeprefix(KEY_PREFIX)
    try:
        kid = jwt.get_unverified_header(token).get("kid")
    except jwt.InvalidTokenError as exc:
        raise InvalidLicenseError("the license key is malformed") from exc
    if not isinstance(kid, str) or kid not in trusted:
        raise InvalidLicenseError("the license key was not signed by stafett.dev")
    try:
        claims = jwt.decode(
            token,
            trusted[kid],
            algorithms=["EdDSA"],
            issuer=ISSUER,
            audience=AUDIENCE,
            options={"require": REQUIRED_CLAIMS},
        )
    except jwt.InvalidTokenError as exc:
        raise InvalidLicenseError(f"the license key is invalid: {exc}") from exc
    license_id, customer_id = claims["jti"], claims["sub"]
    if not isinstance(license_id, str) or not isinstance(customer_id, str):
        raise InvalidLicenseError("the license key is invalid: jti and sub are text")
    accepted = LicenseClaims(LicenseId(license_id), CustomerId(customer_id))
    _log.info(
        "license key accepted",
        extra={"license_id": accepted.license_id, "customer_id": accepted.customer_id},
    )
    return accepted
