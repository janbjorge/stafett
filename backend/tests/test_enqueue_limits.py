"""Enqueue admission control: rate limit and backlog cap (ADR 0030)."""

from __future__ import annotations

import asyncio

import httpx2
from fastapi.testclient import TestClient

from stafett.app import create_app
from stafett.domain.jobs.limits import EnqueueLimits
from stafett.domain.jobs.models import DEFAULT_TENANT_ID
from stafett.domain.schedules.models import CreateSchedule


def _enqueue(client: TestClient) -> httpx2.Response:
    return client.post("/enqueue", json={"url": "https://example.com/hook"})


def test_rate_limit_returns_429_with_retry_after() -> None:
    client = TestClient(
        create_app(limits=EnqueueLimits(rate_per_minute=2, max_active=100))
    )
    accepted = _enqueue(client)
    assert accepted.status_code == 202
    assert _enqueue(client).status_code == 202

    # Reads pass straight through the limiter.
    assert client.get(accepted.json()["status_url"]).status_code == 200

    limited = _enqueue(client)
    assert limited.status_code == 429
    assert "rate limit" in limited.json()["detail"]
    assert 1 <= int(limited.headers["retry-after"]) <= 60


def test_backlog_cap_returns_429_without_retry_after() -> None:
    client = TestClient(
        create_app(limits=EnqueueLimits(rate_per_minute=100, max_active=2))
    )
    assert _enqueue(client).status_code == 202
    assert _enqueue(client).status_code == 202

    full = _enqueue(client)
    assert full.status_code == 429
    assert "backlog" in full.json()["detail"]
    assert "retry-after" not in full.headers


def test_canceled_job_frees_a_backlog_slot() -> None:
    client = TestClient(
        create_app(limits=EnqueueLimits(rate_per_minute=100, max_active=2))
    )
    first = _enqueue(client).json()["id"]
    assert _enqueue(client).status_code == 202
    assert _enqueue(client).status_code == 429

    assert client.delete(f"/jobs/{first}").status_code == 204
    assert _enqueue(client).status_code == 202


def test_schedule_tick_bypasses_enqueue_limits() -> None:
    app = create_app(limits=EnqueueLimits(rate_per_minute=1, max_active=1))
    client = TestClient(app)
    assert _enqueue(client).status_code == 202
    assert _enqueue(client).status_code == 429

    async def fire_due_schedule() -> int:
        service = app.state.schedule_service
        schedule = await service.create(
            DEFAULT_TENANT_ID,
            CreateSchedule(
                name="nightly",
                cron_expression="* * * * *",
                url="https://example.com/hook",
            ),
        )
        return len(await service.tick(now=schedule.next_run_at))

    # The tenant is fully throttled, yet the cron fire still enqueues.
    assert asyncio.run(fire_due_schedule()) == 1


def test_default_app_has_no_limits() -> None:
    client = TestClient(create_app())
    for _ in range(5):
        assert _enqueue(client).status_code == 202


def test_retry_after_falls_back_to_the_full_window() -> None:
    # Defensive branch: a rate-limited tenant always has an oldest job in the
    # window through the API, so exercise the helper directly.
    from stafett.domain.jobs.limits import RATE_WINDOW, _seconds_until_slot_frees
    from stafett.domain.jobs.models import utcnow

    assert _seconds_until_slot_frees(None, utcnow()) == int(RATE_WINDOW.total_seconds())
