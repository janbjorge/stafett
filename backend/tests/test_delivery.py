import httpx2

from stafett.adapters.http import HttpxCallbackClient, StandardWebhooksSigner
from stafett.adapters.queue import (
    InMemoryBackend,
    InMemoryDeliveryLog,
    PollingWorker,
)
from stafett.domain.jobs import (
    DeliveryDisposition,
    DeliveryService,
    Job,
    JobStatus,
    RetryPolicy,
    TenantId,
)

TENANT = TenantId("t1")
SIGNER = StandardWebhooksSigner.from_secret(
    "whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw"
)


def _client(http: httpx2.AsyncClient) -> HttpxCallbackClient:
    return HttpxCallbackClient(http, SIGNER)

async def test_successful_delivery_marks_delivered() -> None:
    backend = InMemoryBackend()
    hits: list[str] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        hits.append(str(request.url))
        return httpx2.Response(200, json={"ok": True})

    job = Job(
        tenant_id=TENANT,
        callback_url="https://example.com/hook",
        payload={"a": 1},
    )
    await backend.enqueue(job)

    attempt_log = InMemoryDeliveryLog()
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler)) as client:
        delivery = DeliveryService(
            backend,
            _client(client),
            RetryPolicy(),
            attempt_log,
        )
        worker = PollingWorker(backend, delivery)
        assert await worker.poll_once() == 1
        assert await worker.poll_once() == 0  # nothing due after delivery

    got = await backend.get(TENANT, job.id)
    assert got is not None
    assert got.status is JobStatus.delivered
    assert got.attempts == 1
    assert hits == ["https://example.com/hook"]
    assert attempt_log.attempts[0].disposition is DeliveryDisposition.delivered
    assert attempt_log.attempts[0].status_code == 200
    assert attempt_log.attempts[0].response_snippet == '{"ok":true}'


async def test_server_error_marks_retrying() -> None:
    backend = InMemoryBackend()
    attempt_log = InMemoryDeliveryLog()

    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(500)

    job = Job(tenant_id=TENANT, callback_url="https://example.com/x")
    await backend.enqueue(job)

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler)) as client:
        delivery = DeliveryService(
            backend,
            _client(client),
            RetryPolicy(),
            attempt_log,
        )
        await PollingWorker(backend, delivery).poll_once()

    got = await backend.get(TENANT, job.id)
    assert got is not None
    assert got.status is JobStatus.retrying
    assert attempt_log.attempts[0].disposition is DeliveryDisposition.retry
    assert attempt_log.attempts[0].status_code == 500


async def test_transport_error_marks_retrying() -> None:
    backend = InMemoryBackend()
    attempt_log = InMemoryDeliveryLog()

    def handler(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("unreachable", request=request)

    job = Job(tenant_id=TENANT, callback_url="https://example.com/x")
    await backend.enqueue(job)

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler)) as client:
        delivery = DeliveryService(
            backend,
            _client(client),
            RetryPolicy(),
            attempt_log,
        )
        await PollingWorker(backend, delivery).poll_once()

    got = await backend.get(TENANT, job.id)
    assert got is not None
    assert got.status is JobStatus.retrying
    assert attempt_log.attempts[0].error == "ConnectError"


async def test_callback_timeout_marks_retrying() -> None:
    backend = InMemoryBackend()
    attempt_log = InMemoryDeliveryLog()

    def handler(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ReadTimeout("callback too slow", request=request)

    job = Job(tenant_id=TENANT, callback_url="https://example.com/slow")
    await backend.enqueue(job)

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler)) as client:
        delivery = DeliveryService(
            backend,
            _client(client),
            RetryPolicy(),
            attempt_log,
        )
        await PollingWorker(backend, delivery).poll_once()

    got = await backend.get(TENANT, job.id)
    assert got is not None
    assert got.status is JobStatus.retrying
    assert attempt_log.attempts[0].error == "ReadTimeout"


async def test_client_error_goes_directly_to_dead() -> None:
    backend = InMemoryBackend()
    attempt_log = InMemoryDeliveryLog()

    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(400, text="x" * 600)

    job = Job(tenant_id=TENANT, callback_url="https://example.com/x")
    await backend.enqueue(job)

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler)) as client:
        delivery = DeliveryService(
            backend,
            _client(client),
            RetryPolicy(),
            attempt_log,
        )
        await PollingWorker(backend, delivery).poll_once()

    got = await backend.get(TENANT, job.id)
    assert got is not None
    assert got.status is JobStatus.dead
    assert attempt_log.attempts[0].disposition is DeliveryDisposition.dead
    assert attempt_log.attempts[0].response_snippet == "x" * 512


async def test_retryable_error_goes_dead_at_max_attempts() -> None:
    backend = InMemoryBackend()
    attempt_log = InMemoryDeliveryLog()

    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(503)

    job = Job(tenant_id=TENANT, callback_url="https://example.com/x")
    await backend.enqueue(job)

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler)) as client:
        delivery = DeliveryService(
            backend,
            _client(client),
            RetryPolicy(max_attempts=1),
            attempt_log,
        )
        await PollingWorker(backend, delivery).poll_once()

    got = await backend.get(TENANT, job.id)
    assert got is not None
    assert got.status is JobStatus.dead
    assert got.attempts == 1
    assert attempt_log.attempts[0].disposition is DeliveryDisposition.dead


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
