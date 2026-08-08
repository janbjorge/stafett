import httpx2

from stafett import __version__
from stafett.adapters.http import (
    HttpxCallbackClient,
    StandardWebhooksSigner,
    TenantFingerprint,
)
from stafett.adapters.http.callbacks import USER_AGENT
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
from stafett.domain.jobs.models import HOP_HEADER, TENANT_HEADER

TENANT = TenantId("t1")
OTHER_TENANT = TenantId("t2")
SIGNER = StandardWebhooksSigner.from_secret("whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw")
FINGERPRINTER = TenantFingerprint.from_secret("whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw")


def _client(http: httpx2.AsyncClient) -> HttpxCallbackClient:
    return HttpxCallbackClient(http, SIGNER, FINGERPRINTER)


async def test_successful_delivery_marks_delivered() -> None:
    backend = InMemoryBackend()
    hits: list[str] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        hits.append(str(request.url))
        return httpx2.Response(200, json={"ok": True})

    job = Job(
        tenant_id=TENANT,
        url="https://example.com/hook",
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

    job = Job(tenant_id=TENANT, url="https://example.com/x")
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

    job = Job(tenant_id=TENANT, url="https://example.com/x")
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

    job = Job(tenant_id=TENANT, url="https://example.com/slow")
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

    job = Job(tenant_id=TENANT, url="https://example.com/x")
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

    job = Job(tenant_id=TENANT, url="https://example.com/x")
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
        await backend.enqueue(Job(tenant_id=TENANT, url=f"https://example.com/{i}"))

    claimed = await backend.acquire_due(limit=2)
    assert len(claimed) == 2
    assert all(job.status is JobStatus.delivering for job in claimed)

    remaining = await backend.acquire_due(limit=10)
    assert len(remaining) == 1


async def _delivered_headers(job: Job, *, times: int = 1) -> list[httpx2.Headers]:
    """Deliver ``job`` and return the headers each attempt actually sent."""
    seen: list[httpx2.Headers] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request.headers)
        return httpx2.Response(204)

    backend = InMemoryBackend()
    await backend.enqueue(job)
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler)) as client:
        delivery = DeliveryService(
            backend,
            _client(client),
            RetryPolicy(),
            InMemoryDeliveryLog(),
        )
        (claimed,) = await backend.acquire_due(limit=1)
        for _ in range(times):
            await delivery.deliver(claimed)
    return seen


async def test_delivery_names_stafett_and_where_to_complain() -> None:
    """The destination's only route back to us is what we put on the wire."""
    (headers,) = await _delivered_headers(
        Job(tenant_id=TENANT, url="https://example.com/hook")
    )
    assert headers["user-agent"] == USER_AGENT
    assert __version__ in headers["user-agent"]
    assert "https://stafett.dev/abuse" in headers["user-agent"]


async def test_delivery_carries_the_tenant_fingerprint() -> None:
    (headers,) = await _delivered_headers(
        Job(tenant_id=TENANT, url="https://example.com/hook")
    )
    assert headers[TENANT_HEADER] == FINGERPRINTER.for_tenant(TENANT)
    # Opaque: the tenant id itself never reaches the destination.
    assert TENANT not in headers[TENANT_HEADER]


async def test_fingerprint_is_stable_across_attempts() -> None:
    """An abuse report quoting one attempt has to match every other attempt."""
    first, second = await _delivered_headers(
        Job(tenant_id=TENANT, url="https://example.com/hook"), times=2
    )
    assert first[TENANT_HEADER] == second[TENANT_HEADER]


async def test_fingerprint_separates_tenants() -> None:
    """Blocking one tenant must not mean blocking all of Stafett."""
    (ours,) = await _delivered_headers(
        Job(tenant_id=TENANT, url="https://example.com/hook")
    )
    (theirs,) = await _delivered_headers(
        Job(tenant_id=OTHER_TENANT, url="https://example.com/hook")
    )
    assert ours[TENANT_HEADER] != theirs[TENANT_HEADER]


async def test_stored_spoof_headers_are_stripped_at_delivery() -> None:
    """Rows written before the enqueue denylist must not drain out spoofed."""
    (headers,) = await _delivered_headers(
        Job(
            tenant_id=TENANT,
            url="https://example.com/hook",
            headers={
                "user-agent": "evil/1.0",
                "x-forwarded-for": "1.2.3.4",
                "host": "victim.internal",
                "x-source": "checkout",
            },
        )
    )
    assert headers["user-agent"] == USER_AGENT
    assert "x-forwarded-for" not in headers
    assert headers["host"] == "example.com"
    # Ordinary forwarded headers still ride along.
    assert headers["x-source"] == "checkout"


async def test_attribution_does_not_displace_existing_headers() -> None:
    (headers,) = await _delivered_headers(
        Job(tenant_id=TENANT, url="https://example.com/hook", hop=2)
    )
    assert headers[HOP_HEADER] == "2"
    assert headers["content-type"] == "application/json"
    assert headers["webhook-id"]
    assert headers["webhook-timestamp"]
    assert headers["webhook-signature"].startswith("v1,")
