"""Cron → HTTP schedules."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from stafett.adapters.persistence import InMemoryScheduleRepository
from stafett.adapters.queue import InMemoryBackend
from stafett.app import create_app
from stafett.config import get_settings
from stafett.domain.jobs import JobService, TenantId
from stafett.domain.schedules import CreateSchedule, ScheduleService

TENANT = TenantId("t1")
OPERATOR_PASSWORD = "operator-test-password"
SESSION_SECRET = "session-test-secret-with-enough-entropy"


@pytest.fixture(autouse=True)
def _settings(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv(
        "STAFETT_DATABASE_URL", "postgresql://u:p@localhost:5432/stafett"
    )
    monkeypatch.setenv("STAFETT_SIGNING_SECRET", "whsec_test")
    monkeypatch.setenv("STAFETT_OPERATOR_PASSWORD", OPERATOR_PASSWORD)
    monkeypatch.setenv("STAFETT_SESSION_SECRET", SESSION_SECRET)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _csrf_from(html: str) -> str:
    match = re.search(r'name="csrf" value="([^"]+)"', html)
    assert match is not None
    return match.group(1)


def _logged_in() -> TestClient:
    client = TestClient(
        create_app(session_secret=SESSION_SECRET), follow_redirects=False
    )
    csrf = _csrf_from(client.get("/login").text)
    assert (
        client.post(
            "/login", data={"password": OPERATOR_PASSWORD, "csrf": csrf}
        ).status_code
        == 303
    )
    return client


async def test_tick_enqueues_due_schedule() -> None:
    backend = InMemoryBackend()
    jobs = JobService(backend)
    schedules = InMemoryScheduleRepository()
    service = ScheduleService(schedules, jobs)

    created = await service.create(
        TENANT,
        CreateSchedule(
            name="every-minute",
            cron_expression="* * * * *",
            url="https://example.com/cron",
            payload={"kind": "tick"},
            priority=2,
        ),
    )
    await schedules.insert(
        replace(
            created,
            next_run_at=datetime.now(UTC) - timedelta(seconds=1),
        )
    )

    enqueued = await service.tick()
    assert len(enqueued) == 1
    assert enqueued[0].url == "https://example.com/cron"
    assert enqueued[0].payload == {"kind": "tick"}
    assert enqueued[0].priority == 2
    assert enqueued[0].dedupe_key is not None

    assert await service.tick() == ()


async def test_delete_stops_further_fires() -> None:
    backend = InMemoryBackend()
    jobs = JobService(backend)
    schedules = InMemoryScheduleRepository()
    service = ScheduleService(schedules, jobs)
    created = await service.create(
        TENANT,
        CreateSchedule(
            name="temp",
            cron_expression="* * * * *",
            url="https://example.com/cron",
        ),
    )
    await schedules.insert(
        replace(created, next_run_at=datetime.now(UTC) - timedelta(seconds=1))
    )
    await service.delete(TENANT, created.id)
    assert await service.tick() == ()


def test_schedules_api_roundtrip() -> None:
    client = TestClient(create_app())
    created = client.post(
        "/schedules",
        json={
            "name": "nightly",
            "cron_expression": "0 3 * * *",
            "url": "https://example.com/cleanup",
            "queue": {"priority": 1},
        },
    )
    assert created.status_code == 201
    body = created.json()
    assert body["name"] == "nightly"
    assert body["cron_expression"] == "0 3 * * *"
    assert body["queue"] == {"priority": 1}
    schedule_id = body["id"]

    listed = client.get("/schedules")
    assert listed.status_code == 200
    assert len(listed.json()) == 1
    assert listed.json()[0]["id"] == schedule_id

    deleted = client.delete(f"/schedules/{schedule_id}")
    assert deleted.status_code == 204
    assert client.get("/schedules").json() == []
    assert client.delete(f"/schedules/{schedule_id}").status_code == 404


def test_schedules_api_rejects_invalid_cron() -> None:
    client = TestClient(create_app())
    resp = client.post(
        "/schedules",
        json={
            "name": "bad",
            "cron_expression": "not-a-cron",
            "url": "https://example.com/x",
        },
    )
    assert resp.status_code == 422


def test_schedules_dashboard_rejects_private_url() -> None:
    client = _logged_in()
    page = client.get("/app/schedules")
    created = client.post(
        "/app/schedules",
        data={
            "name": "ssrf-cron",
            "cron_expression": "0 * * * *",
            "url": "https://127.0.0.1/cron",
            "priority": "0",
            "csrf": _csrf_from(page.text),
        },
    )
    assert created.status_code == 200
    assert "private or unsafe" in created.text
    assert "ssrf-cron" not in client.get("/app/schedules").text


def test_schedules_dashboard_reports_a_bad_priority_inline() -> None:
    """A typo must not swap the page for FastAPI's 422 JSON body."""
    client = _logged_in()
    page = client.get("/app/schedules")
    created = client.post(
        "/app/schedules",
        data={
            "name": "typo-cron",
            "cron_expression": "0 * * * *",
            "url": "https://example.com/typo",
            "priority": "high",
            "csrf": _csrf_from(page.text),
        },
    )
    assert created.status_code == 200
    assert "priority must be an integer" in created.text
    assert "typo-cron" not in client.get("/app/schedules").text


@pytest.mark.parametrize("priority", ["1_0", "+5", " 5 ", "5.0", "٥", "５", "1e3"])
def test_schedules_dashboard_takes_only_plain_decimal_priorities(priority: str) -> None:
    """int() would accept every one of these. No browser sends any of them."""
    client = _logged_in()
    page = client.get("/app/schedules")
    created = client.post(
        "/app/schedules",
        data={
            "name": "odd-cron",
            "cron_expression": "0 * * * *",
            "url": "https://example.com/odd",
            "priority": priority,
            "csrf": _csrf_from(page.text),
        },
    )
    assert created.status_code == 200
    assert "priority must be an integer" in created.text
    assert "odd-cron" not in client.get("/app/schedules").text


def test_schedules_dashboard_treats_a_cleared_priority_as_the_default() -> None:
    """The field is optional, so blank is 0 rather than a rejected number."""
    client = _logged_in()
    page = client.get("/app/schedules")
    created = client.post(
        "/app/schedules",
        data={
            "name": "blank-cron",
            "cron_expression": "0 * * * *",
            "url": "https://example.com/blank",
            "priority": "",
            "csrf": _csrf_from(page.text),
        },
    )
    assert created.status_code == 303
    assert "blank-cron" in client.get("/app/schedules").text


def test_schedules_dashboard_reports_an_out_of_range_priority_inline() -> None:
    """The domain owns the range, but the operator sees it the same way."""
    client = _logged_in()
    page = client.get("/app/schedules")
    created = client.post(
        "/app/schedules",
        data={
            "name": "loud-cron",
            "cron_expression": "0 * * * *",
            "url": "https://example.com/loud",
            "priority": "9999",
            "csrf": _csrf_from(page.text),
        },
    )
    assert created.status_code == 200
    assert "priority must be between" in created.text
    assert "loud-cron" not in client.get("/app/schedules").text


def test_schedules_dashboard_create_and_delete() -> None:
    client = _logged_in()
    page = client.get("/app/schedules")
    assert page.status_code == 200
    assert "Schedules" in page.text

    created = client.post(
        "/app/schedules",
        data={
            "name": "dashboard-cron",
            "cron_expression": "15 * * * *",
            "url": "https://example.com/dash",
            "priority": "0",
            "csrf": _csrf_from(page.text),
        },
    )
    assert created.status_code == 303

    listed = client.get("/app/schedules")
    assert "dashboard-cron" in listed.text
    assert "15 * * * *" in listed.text

    action = re.search(r'action="/app/schedules/([^"]+)/delete"', listed.text)
    assert action is not None
    deleted = client.post(
        f"/app/schedules/{action.group(1)}/delete",
        data={"csrf": _csrf_from(listed.text)},
    )
    assert deleted.status_code == 303
    assert "dashboard-cron" not in client.get("/app/schedules").text


def test_schedules_api_rejects_reserved_header_prefixes() -> None:
    client = TestClient(create_app())
    for name in ("stafett-hops", "webhook-id"):
        resp = client.post(
            "/schedules",
            json={
                "name": "spoofy",
                "cron_expression": "0 3 * * *",
                "url": "https://example.com/x",
                "headers": {name: "spoof"},
            },
        )
        assert resp.status_code == 422, name
        assert "reserved prefix" in resp.text


def test_schedules_api_rejects_oversized_payload() -> None:
    client = TestClient(create_app())
    resp = client.post(
        "/schedules",
        json={
            "name": "big",
            "cron_expression": "0 3 * * *",
            "url": "https://example.com/x",
            "payload": {"blob": "x" * 1_100_000},
        },
    )
    assert resp.status_code == 422
