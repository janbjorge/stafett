"""Pure job domain types.

No Pydantic, FastAPI, httpx, Postgres, or queue-engine types belong here.
"""

from __future__ import annotations

import enum
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime

JobId = uuid.UUID
TenantId = str


def utcnow() -> datetime:
    return datetime.now(UTC)


class JobStatus(enum.StrEnum):
    queued = "queued"
    delivering = "delivering"
    delivered = "delivered"
    failed = "failed"
    dead = "dead"


@dataclass(frozen=True, slots=True)
class EnqueueJob:
    callback_url: str
    payload: object = None
    headers: Mapping[str, str] = field(default_factory=dict)
    delay_seconds: int = 0


@dataclass(frozen=True, slots=True)
class Job:
    tenant_id: TenantId
    callback_url: str
    payload: object = None
    headers: Mapping[str, str] = field(default_factory=dict)
    id: JobId = field(default_factory=uuid.uuid4)
    status: JobStatus = JobStatus.queued
    attempts: int = 0
    created_at: datetime = field(default_factory=utcnow)
    execute_after: datetime = field(default_factory=utcnow)
