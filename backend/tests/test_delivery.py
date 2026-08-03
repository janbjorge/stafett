import httpx

from stafett.adapters.http import HttpxCallbackClient
from stafett.adapters.queue import InMemoryBackend, PollingWorker
from stafett.domain.jobs import DeliveryService, Job, JobStatus, TenantId

TENANT = TenantId("t1")


async def test_successful_delivery_marks_delivered() -> None:
    backend = InMemoryBackend()
    hits: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hits.append(str(request.url))
        return httpx.Response(200, json={"ok": True})

    job = Job(
        tenant_id=TENANT,
        callback_url="https://example.com/hook",
        payload={"a": 1},
    )
    await backend.enqueue(job)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        delivery = DeliveryService(backend, HttpxCallbackClient(client))
        worker = PollingWorker(backend, delivery)
        assert await worker.poll_once() == 1
        assert await worker.poll_once() == 0  # nothing due after delivery

    got = await backend.get(TENANT, job.id)
    assert got is not None
    assert got.status is JobStatus.delivered
    assert got.attempts == 1
    assert hits == ["https://example.com/hook"]


async def test_non_2xx_marks_failed() -> None:
    backend = InMemoryBackend()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500)

    job = Job(tenant_id=TENANT, callback_url="https://example.com/x")
    await backend.enqueue(job)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        delivery = DeliveryService(backend, HttpxCallbackClient(client))
        await PollingWorker(backend, delivery).poll_once()

    got = await backend.get(TENANT, job.id)
    assert got is not None
    assert got.status is JobStatus.failed


async def test_transport_error_marks_failed() -> None:
    backend = InMemoryBackend()

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("unreachable", request=request)

    job = Job(tenant_id=TENANT, callback_url="https://example.com/x")
    await backend.enqueue(job)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        delivery = DeliveryService(backend, HttpxCallbackClient(client))
        await PollingWorker(backend, delivery).poll_once()

    got = await backend.get(TENANT, job.id)
    assert got is not None
    assert got.status is JobStatus.failed


async def test_callback_timeout_marks_failed() -> None:
    backend = InMemoryBackend()

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("callback too slow", request=request)

    job = Job(tenant_id=TENANT, callback_url="https://example.com/slow")
    await backend.enqueue(job)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        delivery = DeliveryService(backend, HttpxCallbackClient(client))
        await PollingWorker(backend, delivery).poll_once()

    got = await backend.get(TENANT, job.id)
    assert got is not None
    assert got.status is JobStatus.failed


async def test_acquire_due_respects_batch_limit() -> None:
    backend = InMemoryBackend()
    for i in range(3):
        await backend.enqueue(
            Job(tenant_id=TENANT, callback_url=f"https://example.com/{i}")
        )

    claimed = await backend.acquire_due(limit=2)
    assert len(claimed) == 2
    assert all(job.status is JobStatus.delivering for job in claimed)

    remaining = await backend.acquire_due(limit=10)
    assert len(remaining) == 1
