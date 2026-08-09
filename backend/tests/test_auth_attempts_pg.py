"""The failed-attempt ledger against a real Postgres (ADR 0042).

This is the store that makes the login limits mean anything across gunicorn
workers, so its window arithmetic and its key separation are worth proving
against the real thing rather than a dictionary.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import timedelta

import pytest
import pytest_asyncio

from stafett.adapters.persistence import open_pool
from stafett.adapters.persistence.auth_attempts import PgAuthAttempts
from stafett.domain.jobs.models import utcnow
from stafett.domain.ratelimit import (
    AttemptScope,
    AuthThrottle,
    TooManyAttemptsError,
    default_limits,
    subject_digest,
)

SUBJECT = subject_digest("203.0.113.4")
OTHER_SUBJECT = subject_digest("198.51.100.7")

WINDOW = timedelta(minutes=15)


@pytest_asyncio.fixture
async def ledger(dsn: str) -> AsyncIterator[PgAuthAttempts]:
    async with open_pool(dsn, max_size=4) as pool:
        yield PgAuthAttempts(pool)


async def test_attempts_inside_the_window_are_counted(
    ledger: PgAuthAttempts,
) -> None:
    now = utcnow()
    for _ in range(3):
        await ledger.record(AttemptScope.password, SUBJECT, now)

    window = await ledger.recent(AttemptScope.password, SUBJECT, since=now - WINDOW)

    assert window.count == 3
    assert window.oldest_at is not None


async def test_attempts_outside_the_window_are_not_counted(
    ledger: PgAuthAttempts,
) -> None:
    now = utcnow()
    await ledger.record(AttemptScope.password, SUBJECT, now - timedelta(hours=2))
    await ledger.record(AttemptScope.password, SUBJECT, now)

    window = await ledger.recent(AttemptScope.password, SUBJECT, since=now - WINDOW)

    assert window.count == 1


async def test_the_window_lower_bound_is_inclusive(ledger: PgAuthAttempts) -> None:
    """Half-open on the far end (ADR 0038): an attempt on the boundary counts once."""
    now = utcnow()
    boundary = now - WINDOW
    await ledger.record(AttemptScope.password, SUBJECT, boundary)

    window = await ledger.recent(AttemptScope.password, SUBJECT, since=boundary)

    assert window.count == 1


async def test_two_scopes_do_not_share_a_counter(ledger: PgAuthAttempts) -> None:
    now = utcnow()
    await ledger.record(AttemptScope.password, SUBJECT, now)

    other = await ledger.recent(AttemptScope.link_verify, SUBJECT, since=now - WINDOW)

    assert other.count == 0


async def test_two_subjects_do_not_share_a_counter(ledger: PgAuthAttempts) -> None:
    now = utcnow()
    await ledger.record(AttemptScope.password, SUBJECT, now)

    other = await ledger.recent(
        AttemptScope.password, OTHER_SUBJECT, since=now - WINDOW
    )

    assert other.count == 0


async def test_clearing_removes_only_that_subject_and_scope(
    ledger: PgAuthAttempts,
) -> None:
    now = utcnow()
    await ledger.record(AttemptScope.password, SUBJECT, now)
    await ledger.record(AttemptScope.password, OTHER_SUBJECT, now)
    await ledger.record(AttemptScope.link_verify, SUBJECT, now)

    await ledger.clear(AttemptScope.password, SUBJECT)

    assert (
        await ledger.recent(AttemptScope.password, SUBJECT, since=now - WINDOW)
    ).count == 0
    assert (
        await ledger.recent(AttemptScope.password, OTHER_SUBJECT, since=now - WINDOW)
    ).count == 1
    assert (
        await ledger.recent(AttemptScope.link_verify, SUBJECT, since=now - WINDOW)
    ).count == 1


async def test_the_sweep_drops_old_rows_and_keeps_current_ones(
    ledger: PgAuthAttempts,
) -> None:
    now = utcnow()
    await ledger.record(AttemptScope.password, SUBJECT, now - timedelta(days=2))
    await ledger.record(AttemptScope.password, SUBJECT, now)

    await ledger.delete_before(now - timedelta(hours=1))

    window = await ledger.recent(
        AttemptScope.password, SUBJECT, since=now - timedelta(days=7)
    )
    assert window.count == 1


async def test_the_throttle_locks_out_and_reports_a_retry_delay(
    ledger: PgAuthAttempts,
) -> None:
    throttle = AuthThrottle(ledger)
    budget = default_limits()[AttemptScope.password].max_attempts

    for _ in range(budget):
        await throttle.record_failure(AttemptScope.password, "203.0.113.4")

    with pytest.raises(TooManyAttemptsError) as caught:
        await throttle.guard(AttemptScope.password, "203.0.113.4")

    assert 0 < caught.value.retry_after_seconds <= WINDOW.total_seconds()


async def test_a_cleared_subject_gets_its_budget_back(
    ledger: PgAuthAttempts,
) -> None:
    throttle = AuthThrottle(ledger)
    budget = default_limits()[AttemptScope.password].max_attempts
    for _ in range(budget):
        await throttle.record_failure(AttemptScope.password, "203.0.113.4")

    await throttle.clear(AttemptScope.password, "203.0.113.4")

    # No exception: the counter is empty again.
    await throttle.guard(AttemptScope.password, "203.0.113.4")


async def test_the_stored_subject_is_a_digest_not_an_address(
    dsn: str, ledger: PgAuthAttempts
) -> None:
    """The ledger must not become a record of who visited from where."""
    await AuthThrottle(ledger).record_failure(AttemptScope.password, "203.0.113.4")

    async with open_pool(dsn, max_size=2) as pool:
        rows = await pool.fetch("SELECT subject_digest FROM stafett_auth_attempts")

    assert [bytes(row["subject_digest"]) for row in rows] == [
        subject_digest("203.0.113.4")
    ]
    assert all(b"203.0.113.4" not in bytes(row["subject_digest"]) for row in rows)


async def test_an_unknown_scope_is_refused_by_the_database(dsn: str) -> None:
    """The CHECK constraint is the backstop for a typo'd scope string."""
    import asyncpg

    async with open_pool(dsn, max_size=2) as pool:
        with pytest.raises(asyncpg.PostgresError):
            await pool.execute(
                """
                INSERT INTO stafett_auth_attempts (scope, subject_digest, created_at)
                VALUES ('not-a-scope', $1, now())
                """,
                SUBJECT,
            )
