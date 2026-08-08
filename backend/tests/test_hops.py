"""Delivery hop counting and reserved header prefixes (ADR 0032)."""

from __future__ import annotations

import asyncio

import httpx2
from fastapi.testclient import TestClient

from stafett.adapters.http import (
    HttpxCallbackClient,
    StandardWebhooksSigner,
    TenantFingerprint,
)
from stafett.adapters.queue.memory import InMemoryBackend, InMemoryDeliveryLog
from stafett.app import create_app
from stafett.domain.jobs import DeliveryService, Job, RetryPolicy, TenantId
from stafett.domain.jobs.models import HOP_HEADER, MAX_DELIVERY_HOPS

SIGNER = StandardWebhooksSigner.from_secret("whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw")
FINGERPRINTER = TenantFingerprint.from_secret("whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw")


def _enqueue(
    client: TestClient, headers: dict[str, str] | None = None
) -> httpx2.Response:
    return client.post(
        "/enqueue", json={"url": "https://example.com/hook"}, headers=headers
    )


def test_enqueue_without_hop_header_starts_a_fresh_chain() -> None:
    backend = InMemoryBackend()
    client = TestClient(create_app(backend))
    job_id = _enqueue(client).json()["id"]
    (job,) = backend.snapshot(TenantId("default"))
    assert str(job.id) == job_id
    assert job.hop == 0


def test_forwarded_hop_header_deepens_the_chain() -> None:
    backend = InMemoryBackend()
    client = TestClient(create_app(backend))
    response = _enqueue(client, headers={HOP_HEADER: "1"})
    assert response.status_code == 202
    (job,) = backend.snapshot(TenantId("default"))
    assert job.hop == 2


def test_chain_past_the_hop_limit_is_rejected() -> None:
    client = TestClient(create_app())
    at_limit = _enqueue(client, headers={HOP_HEADER: str(MAX_DELIVERY_HOPS - 1)})
    assert at_limit.status_code == 202

    too_deep = _enqueue(client, headers={HOP_HEADER: str(MAX_DELIVERY_HOPS)})
    assert too_deep.status_code == 422
    assert "delivery chain too deep" in too_deep.json()["detail"]


def test_garbage_hop_header_counts_as_a_fresh_chain() -> None:
    backend = InMemoryBackend()
    client = TestClient(create_app(backend))
    for value in ("abc", "-3", ""):
        assert _enqueue(client, headers={HOP_HEADER: value}).status_code == 202
    assert all(job.hop == 0 for job in backend.snapshot(TenantId("default")))


def test_reserved_forward_header_prefixes_are_rejected() -> None:
    client = TestClient(create_app())
    for name in (HOP_HEADER, "X-Stafett-Anything", "webhook-id", "Webhook-Signature"):
        response = client.post(
            "/enqueue",
            json={"url": "https://example.com/hook", "headers": {name: "spoof"}},
        )
        assert response.status_code == 422, name
        assert "reserved prefix" in response.text


def test_delivery_posts_carry_the_hop_header() -> None:
    seen: list[str | None] = []

    def destination(request: httpx2.Request) -> httpx2.Response:
        seen.append(request.headers.get(HOP_HEADER))
        return httpx2.Response(204)

    async def deliver() -> None:
        backend = InMemoryBackend()
        job = Job(tenant_id=TenantId("default"), url="https://example.com/hook", hop=2)
        await backend.enqueue(job)
        async with httpx2.AsyncClient(
            transport=httpx2.MockTransport(destination)
        ) as http:
            service = DeliveryService(
                backend,
                HttpxCallbackClient(http, SIGNER, FINGERPRINTER),
                RetryPolicy(),
                InMemoryDeliveryLog(),
            )
            (claimed,) = await backend.acquire_due(limit=1)
            await service.deliver(claimed)

    asyncio.run(deliver())
    assert seen == ["2"]
