"""GET /jobs/{id} promoted to Server-Sent Events."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from dataclasses import replace
from typing import cast

import orjson
import pytest
from fastapi import Request
from fastapi.testclient import TestClient

from stafett.adapters.api.jobs import job_status_stream
from stafett.adapters.events import SSE_MEDIA_TYPE, JobChanged, JobEventBroker
from stafett.adapters.queue.memory import InMemoryBackend
from stafett.app import build_services, create_api_app
from stafett.domain.jobs import JobService, JobStatus
from stafett.domain.jobs.models import DEFAULT_TENANT_ID, EnqueueJob, JobId
from stafett.domain.jobs.views import JobState

TENANT = DEFAULT_TENANT_ID
SSE_HEADERS = {"accept": SSE_MEDIA_TYPE}


class _StubRequest:
    """Only ``is_disconnected`` is consulted by the stream."""

    def __init__(self) -> None:
        self.disconnected = False

    async def is_disconnected(self) -> bool:
        return self.disconnected


async def _enqueue(backend: InMemoryBackend) -> tuple[JobService, JobState]:
    """Enqueue and read it back, because the stream works from state."""
    service = JobService(backend)
    job = await service.enqueue(
        TENANT,
        EnqueueJob(url="https://example.com/hook"),
    )
    state = await service.get(TENANT, job.id)
    return service, state


def _stream(
    backend: InMemoryBackend,
    service: JobService,
    job: JobState,
    broker: JobEventBroker | None,
    request: _StubRequest | None = None,
) -> AsyncIterator[dict[str, str]]:
    return job_status_stream(
        cast(Request, request or _StubRequest()),
        service,
        TENANT,
        job,
        broker,
    )


def _move(backend: InMemoryBackend, job_id: JobId, **changes: object) -> None:
    backend._jobs[job_id] = replace(backend._jobs[job_id], **changes)  # type: ignore[arg-type]


def _changed(job_id: JobId) -> JobChanged:
    return JobChanged(tenant_id=TENANT, job_id=job_id)


# ------------------------------------------------------- content negotiation


def test_a_plain_request_still_returns_json() -> None:
    """The default ``Accept: */*`` must not be promoted to a stream."""
    client = TestClient(create_api_app())
    job_id = client.post("/enqueue", json={"url": "https://example.com/hook"}).json()[
        "id"
    ]

    response = client.get(f"/jobs/{job_id}")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    assert response.json()["status"] == "queued"


def test_accepting_event_stream_opens_a_stream_with_the_current_status() -> None:
    backend = InMemoryBackend()
    client = TestClient(create_api_app(build_services(queue=backend)))
    job_id = JobId(
        uuid.UUID(
            client.post("/enqueue", json={"url": "https://example.com/hook"}).json()[
                "id"
            ]
        )
    )
    # Terminal on the first read, so the stream ends without waiting for a poll.
    _move(backend, job_id, status=JobStatus.delivered, attempts=1)

    with client.stream("GET", f"/jobs/{job_id}", headers=SSE_HEADERS) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith(SSE_MEDIA_TYPE)
        body = "".join(response.iter_text())

    assert "event: status" in body
    assert "event: end" in body
    payload = orjson.loads(body.split("data: ", 1)[1].split("\n", 1)[0])
    assert payload == {
        "id": str(job_id),
        "status": "delivered",
        "attempts": 1,
        "created_at": payload["created_at"],
    }


def test_an_unknown_job_is_a_404_not_an_error_frame() -> None:
    client = TestClient(create_api_app())

    response = client.get(f"/jobs/{JobId(uuid.uuid4())}", headers=SSE_HEADERS)

    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/json")
    assert response.json()["detail"] == "job not found"


def test_a_streamed_response_is_never_gzipped() -> None:
    """Compression buffers a streaming body, so live updates would stall."""
    backend = InMemoryBackend()
    client = TestClient(create_api_app(build_services(queue=backend)))
    job_id = JobId(
        uuid.UUID(
            client.post("/enqueue", json={"url": "https://example.com/hook"}).json()[
                "id"
            ]
        )
    )
    _move(backend, job_id, status=JobStatus.dead, attempts=5)

    response = client.get(
        f"/jobs/{job_id}",
        headers={**SSE_HEADERS, "accept-encoding": "gzip"},
    )

    assert response.headers.get("content-encoding") != "gzip"


# -------------------------------------------------------------- stream body


async def test_the_first_frame_is_the_status_the_plain_request_would_return() -> None:
    backend = InMemoryBackend()
    service, job = await _enqueue(backend)

    stream = _stream(backend, service, job, JobEventBroker())
    first = await anext(stream)

    assert first["event"] == "status"
    assert orjson.loads(first["data"])["status"] == "queued"


async def test_a_change_notification_pushes_the_new_status() -> None:
    backend = InMemoryBackend()
    service, job = await _enqueue(backend)
    broker = JobEventBroker()
    stream = _stream(backend, service, job, broker)
    await anext(stream)

    _move(backend, job.id, status=JobStatus.retrying, attempts=1)
    broker.publish(_changed(job.id))

    pushed = await asyncio.wait_for(anext(stream), timeout=1)
    assert orjson.loads(pushed["data"])["status"] == "retrying"
    assert orjson.loads(pushed["data"])["attempts"] == 1


async def test_a_terminal_status_ends_the_stream() -> None:
    backend = InMemoryBackend()
    service, job = await _enqueue(backend)
    broker = JobEventBroker()
    stream = _stream(backend, service, job, broker)
    await anext(stream)

    _move(backend, job.id, status=JobStatus.delivered, attempts=1)
    broker.publish(_changed(job.id))

    assert orjson.loads((await anext(stream))["data"])["status"] == "delivered"
    assert await anext(stream) == {"event": "end", "data": "delivered"}
    with pytest.raises(StopAsyncIteration):
        await anext(stream)


async def test_a_job_that_is_already_finished_ends_immediately() -> None:
    """ "Ask for current" still works on a job that will never move again."""
    backend = InMemoryBackend()
    service, job = await _enqueue(backend)
    _move(backend, job.id, status=JobStatus.canceled)
    finished = await service.get(TENANT, job.id)

    stream = _stream(backend, service, finished, JobEventBroker())

    assert orjson.loads((await anext(stream))["data"])["status"] == "canceled"
    assert await anext(stream) == {"event": "end", "data": "canceled"}
    with pytest.raises(StopAsyncIteration):
        await anext(stream)


async def test_another_job_in_the_same_tenant_is_ignored() -> None:
    backend = InMemoryBackend()
    service, job = await _enqueue(backend)
    _, other = await _enqueue(backend)
    broker = JobEventBroker()
    stream = _stream(backend, service, job, broker)
    await anext(stream)

    _move(backend, other.id, status=JobStatus.delivered, attempts=1)
    broker.publish(_changed(other.id))

    with pytest.raises(TimeoutError):
        await asyncio.wait_for(anext(stream), timeout=0.5)


async def test_a_notification_that_changes_nothing_pushes_nothing() -> None:
    """State is re-read, so a repeated notification is not a repeated frame."""
    backend = InMemoryBackend()
    service, job = await _enqueue(backend)
    broker = JobEventBroker()
    stream = _stream(backend, service, job, broker)
    await anext(stream)

    for _ in range(5):
        broker.publish(_changed(job.id))

    with pytest.raises(TimeoutError):
        await asyncio.wait_for(anext(stream), timeout=0.5)


async def test_a_dropped_notification_is_recovered_by_the_reconcile_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The feed is a hint: the terminal state must arrive even with no event."""
    monkeypatch.setattr("stafett.adapters.api.jobs.RECONCILE_SECONDS", 0.05)
    backend = InMemoryBackend()
    service, job = await _enqueue(backend)
    stream = _stream(backend, service, job, JobEventBroker())
    await anext(stream)

    _move(backend, job.id, status=JobStatus.dead, attempts=5)

    pushed = await asyncio.wait_for(anext(stream), timeout=1)
    assert orjson.loads(pushed["data"])["status"] == "dead"


async def test_without_a_change_feed_the_stream_polls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The in-memory app has no Postgres to listen to and must still work."""
    monkeypatch.setattr("stafett.adapters.api.jobs.POLL_SECONDS", 0.05)
    backend = InMemoryBackend()
    service, job = await _enqueue(backend)
    stream = _stream(backend, service, job, None)
    await anext(stream)

    _move(backend, job.id, status=JobStatus.delivered, attempts=1)

    pushed = await asyncio.wait_for(anext(stream), timeout=1)
    assert orjson.loads(pushed["data"])["status"] == "delivered"


async def test_the_subscription_is_released_when_the_client_goes_away() -> None:
    backend = InMemoryBackend()
    service, job = await _enqueue(backend)
    broker = JobEventBroker()
    request = _StubRequest()
    stream = _stream(backend, service, job, broker, request)
    await anext(stream)
    assert broker.subscriber_count == 1

    request.disconnected = True
    broker.publish(_changed(job.id))
    with pytest.raises(StopAsyncIteration):
        await anext(stream)

    assert broker.subscriber_count == 0
