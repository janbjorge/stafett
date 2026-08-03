"""Pure schedule domain types."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import NewType

from stafett.domain.jobs.models import TenantId, utcnow

ScheduleId = NewType("ScheduleId", uuid.UUID)

MAX_SCHEDULE_NAME_LENGTH = 128
MAX_CRON_EXPRESSION_LENGTH = 128


def new_schedule_id() -> ScheduleId:
    return ScheduleId(uuid.uuid4())


@dataclass(frozen=True, slots=True)
class CreateSchedule:
    name: str
    cron_expression: str
    callback_url: str
    payload: object = None
    headers: Mapping[str, str] = field(default_factory=dict)
    priority: int = 0


@dataclass(frozen=True, slots=True)
class Schedule:
    tenant_id: TenantId
    name: str
    cron_expression: str
    callback_url: str
    payload: object = None
    headers: Mapping[str, str] = field(default_factory=dict)
    id: ScheduleId = field(default_factory=new_schedule_id)
    priority: int = 0
    enabled: bool = True
    next_run_at: datetime = field(default_factory=utcnow)
    last_enqueued_at: datetime | None = None
    created_at: datetime = field(default_factory=utcnow)

    def fire_dedupe_key(self, fire_at: datetime) -> str:
        """Engine key for one occurrence — blocks overlapping ticks."""
        return f"{self.id}:{fire_at.isoformat()}"
