"""Tenant identity for portal accounts.

No Pydantic, FastAPI, or Postgres types belong here.
"""

from __future__ import annotations

import re
import secrets
from typing import NewType

TenantId = NewType("TenantId", str)

# Minted, never chosen: an account's email or company name must not be able to
# become one. The human-facing name for an account is separate.
TENANT_ID_PREFIX = "ten_"
TENANT_ID_DIGITS = 12
TENANT_ID_PATTERN = re.compile(rf"^{TENANT_ID_PREFIX}[0-9a-f]{{{TENANT_ID_DIGITS}}}$")

# What the operator-password session and the in-memory app act as. Shaped like
# a minted id so nothing downstream has to special case it.
DEFAULT_TENANT_ID = TenantId(f"{TENANT_ID_PREFIX}{'0' * TENANT_ID_DIGITS}")


def new_tenant_id() -> TenantId:
    return TenantId(f"{TENANT_ID_PREFIX}{secrets.token_hex(TENANT_ID_DIGITS // 2)}")


def is_public_tenant_id(value: str) -> bool:
    return TENANT_ID_PATTERN.match(value) is not None
