"""Stafett-owned job models.

These are the product's vocabulary — deliberately independent of any queue
engine (decision 0003). ``tenant_id`` is present from day one (0004) even while
the first slice runs single-tenant.
"""

from __future__ import annotations

import enum
import uuid
from datetime import UTC, datetime

from pydantic import AnyHttpUrl, BaseModel, Field, JsonValue

JobId = uuid.UUID
TenantId = str


def _utcnow() -> datetime:
    return datetime.now(UTC)


class JobStatus(enum.StrEnum):
    """Lifecycle a caller can observe via the status endpoint."""

    queued = "queued"
    delivering = "delivering"
    delivered = "delivered"
    failed = "failed"
    dead = "dead"


class EnqueueRequest(BaseModel):
    """Body of ``POST /enqueue``."""

    callback_url: AnyHttpUrl
    payload: JsonValue = None
    headers: dict[str, str] = Field(default_factory=dict)
    # Optional deferral in seconds; delivery not attempted before then.
    delay_seconds: int = Field(default=0, ge=0)


class Job(BaseModel):
    """A unit of work Stafett owns and delivers."""

    id: JobId = Field(default_factory=uuid.uuid4)
    tenant_id: TenantId
    callback_url: AnyHttpUrl
    payload: JsonValue = None
    headers: dict[str, str] = Field(default_factory=dict)
    status: JobStatus = JobStatus.queued
    attempts: int = 0
    created_at: datetime = Field(default_factory=_utcnow)
    execute_after: datetime = Field(default_factory=_utcnow)


class EnqueueResponse(BaseModel):
    """Response to ``POST /enqueue`` — MCP call-now / fetch-later shape."""

    id: JobId
    status: JobStatus
    status_url: str


class JobStatusResponse(BaseModel):
    """Response to ``GET /jobs/{id}``."""

    id: JobId
    status: JobStatus
    attempts: int
    created_at: datetime
