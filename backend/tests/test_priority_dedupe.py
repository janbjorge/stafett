"""Priority ordering and client-supplied dedupe keys."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from stafett.adapters.queue import InMemoryBackend
from stafett.app import create_app
from stafett.domain.jobs import (
    DuplicateDedupeKeyError,
    EnqueueJob,
    Job,
    JobService,
    JobStatus,
    TenantId,
)
from stafett.domain.jobs.delivery import DeliveryDisposition, DeliveryOutcome

TENANT = TenantId("t1")


async def test_memory_acquire_due_orders_by_priority_desc() -> None:
    backend = InMemoryBackend()
    low = Job(
        tenant_id=TENANT,
        url="https://example.com/low",
        priority=-5,
        created_at=datetime.now(UTC) - timedelta(seconds=10),
    )
    high = Job(
        tenant_id=TENANT,
        url="https://example.com/high",
        priority=10,
        created_at=datetime.now(UTC),
    )
    await backend.enqueue(low)
    await backend.enqueue(high)

    claimed = await backend.acquire_due(limit=2)
    assert [job.priority for job in claimed] == [10, -5]


async def test_memory_rejects_active_dedupe_key() -> None:
    backend = InMemoryBackend()
    first = Job(
        tenant_id=TENANT,
        url="https://example.com/a",
        dedupe_key="order-42",
    )
    await backend.enqueue(first)

    second = Job(
        tenant_id=TENANT,
        url="https://example.com/b",
        dedupe_key="order-42",
    )
    try:
        await backend.enqueue(second)
    except DuplicateDedupeKeyError as exc:
        assert exc.dedupe_key == "order-42"
    else:
        raise AssertionError("expected DuplicateDedupeKeyError")


def _delivered() -> DeliveryOutcome:
    return DeliveryOutcome(
        disposition=DeliveryDisposition.delivered,
        attempt=1,
        status_code=200,
        error=None,
        latency_ms=5,
        response_snippet=None,
    )


async def test_memory_allows_dedupe_key_after_terminal_status() -> None:
    backend = InMemoryBackend()
    first = Job(
        tenant_id=TENANT,
        url="https://example.com/a",
        dedupe_key="order-42",
    )
    await backend.enqueue(first)
    (claimed,) = await backend.acquire_due(limit=1)
    await backend.record_attempt(
        claimed, status=JobStatus.delivered, outcome=_delivered()
    )

    second = Job(
        tenant_id=TENANT,
        url="https://example.com/b",
        dedupe_key="order-42",
    )
    await backend.enqueue(second)
    got = await backend.get(TENANT, second.id)
    assert got is not None


def test_enqueue_api_accepts_priority_and_dedupe_key() -> None:
    client = TestClient(create_app())
    resp = client.post(
        "/enqueue",
        json={
            "url": "https://example.com/hook",
            "queue": {"priority": 7, "dedupe_key": "ship-1"},
        },
    )
    assert resp.status_code == 202


def test_enqueue_api_rejects_duplicate_dedupe_key_with_409() -> None:
    client = TestClient(create_app())
    body = {
        "url": "https://example.com/hook",
        "queue": {"dedupe_key": "ship-1"},
    }
    assert client.post("/enqueue", json=body).status_code == 202
    conflict = client.post("/enqueue", json=body)
    assert conflict.status_code == 409
    assert conflict.json()["detail"] == "dedupe key already active"


def test_enqueue_api_rejects_out_of_range_priority() -> None:
    client = TestClient(create_app())
    resp = client.post(
        "/enqueue",
        json={"url": "https://example.com/hook", "queue": {"priority": 101}},
    )
    assert resp.status_code == 422


def test_enqueue_api_rejects_top_level_queue_knobs() -> None:
    """Pre-ADR-0028 flat knobs are forbidden, not silently ignored."""
    client = TestClient(create_app())
    resp = client.post(
        "/enqueue",
        json={
            "url": "https://example.com/hook",
            "priority": 7,
            "dedupe_key": "ship-1",
        },
    )
    assert resp.status_code == 422


async def test_job_service_passes_priority_and_dedupe() -> None:
    backend = InMemoryBackend()
    service = JobService(backend)
    job = await service.enqueue(
        TENANT,
        EnqueueJob(
            url="https://example.com/hook",
            priority=3,
            dedupe_key="abc",
        ),
    )
    assert job.priority == 3
    assert job.dedupe_key == "abc"
    assert job.engine_dedupe_key == "abc"
