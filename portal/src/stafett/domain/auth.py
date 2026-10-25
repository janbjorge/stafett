"""Secret digests for credentials the portal shows once.

Only the SHA-256 digest of a secret is persisted, so a leaked table yields no
usable credentials.
"""

from __future__ import annotations

import hashlib


def digest_secret(secret: str) -> bytes:
    return hashlib.sha256(secret.encode()).digest()
