"""Cron expression helpers for schedules."""

from __future__ import annotations

from datetime import UTC, datetime

from croniter import croniter

from stafett.domain.schedules.errors import InvalidCronExpressionError


def assert_valid_cron(expression: str) -> str:
    normalized = " ".join(expression.split())
    if not croniter.is_valid(normalized):
        raise InvalidCronExpressionError(expression)
    return normalized


def next_run_after(expression: str, after: datetime) -> datetime:
    """Return the next fire time strictly after ``after`` (UTC)."""
    normalized = assert_valid_cron(expression)
    base = after.astimezone(UTC)
    nxt = croniter(normalized, base).get_next(datetime)
    if nxt.tzinfo is None:
        return nxt.replace(tzinfo=UTC)
    return nxt.astimezone(UTC)
