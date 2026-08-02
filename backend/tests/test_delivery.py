import httpx

from stafett.delivery import DeliveryWorker
from stafett.models import Job, JobStatus
from stafett.queue import InMemoryBackend


async def test_successful_delivery_marks_delivered() -> None:
    backend = InMemoryBackend()
    hits: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hits.append(str(request.url))
        return httpx.Response(200, json={"ok": True})

    job = Job(
        tenant_id="t1",
        callback_url="https://example.com/hook",
        payload={"a": 1},
    )
    await backend.enqueue(job)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        worker = DeliveryWorker(backend, client)
        assert await worker.poll_once() == 1
        assert await worker.poll_once() == 0  # nothing due after delivery

    got = await backend.get("t1", job.id)
    assert got is not None
    assert got.status is JobStatus.delivered
    assert got.attempts == 1
    assert hits == ["https://example.com/hook"]


async def test_non_2xx_marks_failed() -> None:
    backend = InMemoryBackend()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500)

    job = Job(tenant_id="t1", callback_url="https://example.com/x")
    await backend.enqueue(job)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await DeliveryWorker(backend, client).poll_once()

    got = await backend.get("t1", job.id)
    assert got is not None
    assert got.status is JobStatus.failed
