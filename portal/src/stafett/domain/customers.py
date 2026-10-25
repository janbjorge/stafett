"""Customer identity for portal accounts.

No Pydantic, FastAPI, or Postgres types belong here.
"""

from __future__ import annotations

import re
import secrets
from typing import NewType

CustomerId = NewType("CustomerId", str)

# Minted, never chosen: an account's email or company name must not be able to
# become one. The human-facing name for an account is separate.
CUSTOMER_ID_PREFIX = "cus_"
CUSTOMER_ID_DIGITS = 12
CUSTOMER_ID_PATTERN = re.compile(
    rf"^{CUSTOMER_ID_PREFIX}[0-9a-f]{{{CUSTOMER_ID_DIGITS}}}$"
)

# What the operator-password session and the in-memory app act as. Shaped like
# a minted id so nothing downstream has to special case it.
DEFAULT_CUSTOMER_ID = CustomerId(f"{CUSTOMER_ID_PREFIX}{'0' * CUSTOMER_ID_DIGITS}")


def new_customer_id() -> CustomerId:
    return CustomerId(
        f"{CUSTOMER_ID_PREFIX}{secrets.token_hex(CUSTOMER_ID_DIGITS // 2)}"
    )


def is_public_customer_id(value: str) -> bool:
    return CUSTOMER_ID_PATTERN.match(value) is not None
