"""Best-effort job cancel via DELETE /jobs/{id}."""

from __future__ import annotations

import uuid
from dataclasses import replace

from fastapi.testclient import TestClient

from stafett.adapters.queue.memory import InMemoryBackend
from stafett.app import build_services, create_api_app
from stafett.domain.jobs import JobId, JobService, JobStatus, TenantId
from stafett.domain.jobs.models import EnqueueJob

TENANT = TenantId("tenant-cancel")


def test_delete_cancels_queued_job() -> None:
    client = TestClient(create_api_app())
    job_id = client.post("/enqueue", json={"url": "https://example.com/hook"}).json()[
        "id"
    ]

    deleted = client.delete(f"/jobs/{job_id}")
    assert deleted.status_code == 204
    assert deleted.content == b""

    status = client.get(f"/jobs/{job_id}")
    assert status.status_code == 200
    assert status.json()["status"] == "canceled"


async def test_delete_leaves_delivering_job_alone() -> None:
    backend = InMemoryBackend()
    service = JobService(backend)
    job = await service.enqueue(
        TENANT,
        EnqueueJob(url="https://example.com/hook"),
    )
    claimed = await backend.acquire_due(limit=1)
    assert claimed[0].status is JobStatus.delivering

    canceled = await service.delete(TENANT, job.id)
    assert canceled is False
    stored = await backend.get(TENANT, job.id)
    assert stored is not None
    assert stored.status is JobStatus.delivering


def test_delete_unknown_job_returns_404() -> None:
    client = TestClient(create_api_app())
    resp = client.delete(f"/jobs/{JobId(uuid.uuid4())}")
    assert resp.status_code == 404


def test_delete_terminal_job_is_best_effort_success() -> None:
    backend = InMemoryBackend()
    client = TestClient(create_api_app(build_services(queue=backend)))
    job_id = JobId(
        uuid.UUID(
            client.post("/enqueue", json={"url": "https://example.com/hook"}).json()[
                "id"
            ]
        )
    )
    stored = backend._jobs[job_id]
    backend._jobs[job_id] = replace(stored, status=JobStatus.delivered, attempts=1)

    assert client.delete(f"/jobs/{job_id}").status_code == 204
    assert client.get(f"/jobs/{job_id}").json()["status"] == "delivered"
