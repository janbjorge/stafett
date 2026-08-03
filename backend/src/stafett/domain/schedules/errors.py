"""Schedule-domain failures. HTTP adapters translate these at the boundary."""

from __future__ import annotations

from stafett.domain.schedules.models import ScheduleId


class ScheduleNotFoundError(Exception):
    def __init__(self, schedule_id: ScheduleId) -> None:
        self.schedule_id = schedule_id
        super().__init__(f"Schedule {schedule_id} not found")


class InvalidCronExpressionError(Exception):
    def __init__(self, expression: str) -> None:
        self.expression = expression
        super().__init__(f"Invalid cron expression: {expression!r}")
