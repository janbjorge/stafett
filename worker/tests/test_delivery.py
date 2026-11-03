"""One attempt against a mock receiver: signing, retry, backoff, dead letters."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Sequence
from datetime import UTC, datetime, timedelta

import httpx2
import pytest
import pytest_asyncio
from standardwebhooks.webhooks import Webhook

from stafett_worker.delivery import USER_AGENT, Deliverer
from stafett_worker.envelope import DeliveryEnvelope
from stafett_worker.policy import Disposition, Failure, RetryPolicy
from stafett_worker.signing import StandardWebhooksSigner

SECRET = "whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw"
POLICY = RetryPolicy(
    max_attempts=3,
    initial_delay=timedelta(seconds=1),
    max_delay=timedelta(seconds=3),
    multiplier=2.0,
)

Handler = Callable[[httpx2.Request], httpx2.Response]


class Receiver:
    def __init__(self) -> None:
        self.requests: list[httpx2.Request] = []
        self.answer: Handler = lambda _: httpx2.Response(204)

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        return self.answer(request)


@pytest.fixture
def receiver() -> Receiver:
    return Receiver()


@pytest_asyncio.fixture
async def client(receiver: Receiver) -> AsyncIterator[httpx2.AsyncClient]:
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(receiver)) as client:
        yield client


def deliverer(
    client: httpx2.AsyncClient,
    *,
    block_private_urls: bool = False,
    signed: bool = True,
) -> Deliverer:
    async def resolver(host: str) -> Sequence[str]:
        return ["10.0.0.7"]

    return Deliverer(
        client=client,
        signer=StandardWebhooksSigner.from_secret(SECRET) if signed else None,
        policy=POLICY,
        block_private_urls=block_private_urls,
        resolve=resolver,
    )


def envelope(url: str = "https://hooks.example.com/orders") -> DeliveryEnvelope:
    return DeliveryEnvelope.new(
        url=url,
        payload='{"order": 42}',
        headers={"Authorization": "Bearer t", "webhook-id": "forged"},
    )


async def test_success_posts_the_signed_payload(
    client: httpx2.AsyncClient, receiver: Receiver
) -> None:
    sent = envelope()
    outcome = await deliverer(client).deliver(sent, attempt=1)

    assert outcome.disposition is Disposition.delivered
    assert outcome.reason == "HTTP 204"
    [request] = receiver.requests
    assert request.content == b'{"order": 42}'
    assert outcome.sent_bytes == len(request.content)
    # No guess: the caller sets content-type, or none goes out.
    assert "content-type" not in request.headers
    assert request.headers["user-agent"] == USER_AGENT
    assert request.headers["authorization"] == "Bearer t"
    assert request.headers["webhook-id"] == sent.msg_id
    Webhook(SECRET).verify(request.content.decode(), dict(request.headers))


async def test_unsigned_sends_no_webhook_headers_of_its_own(
    client: httpx2.AsyncClient, receiver: Receiver
) -> None:
    sent = DeliveryEnvelope.new(
        url="https://hooks.example.com/orders",
        payload='{"order": 42}',
        headers={"webhook-signature": "v1,presigned", "webhook-timestamp": "1"},
    )
    await deliverer(client, signed=False).deliver(sent, attempt=1)

    [request] = receiver.requests
    assert request.headers["webhook-signature"] == "v1,presigned"
    assert request.headers["webhook-timestamp"] == "1"
    assert "webhook-id" not in request.headers


async def test_signing_overrides_the_callers_signature_headers(
    client: httpx2.AsyncClient, receiver: Receiver
) -> None:
    sent = DeliveryEnvelope.new(
        url="https://hooks.example.com/orders",
        payload='{"order": 42}',
        headers={"webhook-signature": "v1,presigned", "webhook-source": "app"},
    )
    await deliverer(client).deliver(sent, attempt=1)

    [request] = receiver.requests
    assert request.headers["webhook-signature"] != "v1,presigned"
    assert request.headers["webhook-source"] == "app"
    Webhook(SECRET).verify(request.content.decode(), dict(request.headers))


async def test_the_callers_user_agent_and_content_type_win(
    client: httpx2.AsyncClient, receiver: Receiver
) -> None:
    sent = DeliveryEnvelope.new(
        url="https://hooks.example.com/orders",
        payload='{"order": 42}',
        headers={"User-Agent": "shop/2", "Content-Type": "application/vnd.shop+json"},
    )
    await deliverer(client).deliver(sent, attempt=1)

    [request] = receiver.requests
    assert request.headers["user-agent"] == "shop/2"
    assert request.headers["content-type"] == "application/vnd.shop+json"


@pytest.mark.parametrize("signed", [True, False])
async def test_the_payload_goes_out_byte_for_byte(
    client: httpx2.AsyncClient, receiver: Receiver, signed: bool
) -> None:
    form = "order=42&note=caf%C3%A9"
    sent = DeliveryEnvelope.new(
        url="https://hooks.example.com/orders",
        payload=form,
        headers={"content-type": "application/x-www-form-urlencoded"},
    )
    outcome = await deliverer(client, signed=signed).deliver(sent, attempt=1)

    [request] = receiver.requests
    assert request.content == form.encode()
    assert outcome.sent_bytes == len(form)
    assert request.headers["content-type"] == "application/x-www-form-urlencoded"
    if signed:
        # verify() also parses the body as JSON, so check the signature itself.
        expected = Webhook(SECRET).sign(
            msg_id=request.headers["webhook-id"],
            timestamp=datetime.fromtimestamp(
                int(request.headers["webhook-timestamp"]), UTC
            ),
            data=form,
        )
        assert request.headers["webhook-signature"] == expected


async def test_a_stored_header_http_cannot_carry_is_dropped_not_fatal(
    client: httpx2.AsyncClient, receiver: Receiver
) -> None:
    # Rows written straight through pgqueuer skip the API's validation.
    sent = DeliveryEnvelope.new(
        url="https://hooks.example.com/orders",
        payload='{"order": 42}',
        headers={"x-note": "café", "content-length": "1", "x-ok": "1"},
    )
    outcome = await deliverer(client).deliver(sent, attempt=1)

    assert outcome.disposition is Disposition.delivered
    [request] = receiver.requests
    assert "x-note" not in request.headers
    assert request.headers["content-length"] == str(len(request.content))
    assert request.headers["x-ok"] == "1"


async def test_server_error_retries_with_backoff(
    client: httpx2.AsyncClient, receiver: Receiver
) -> None:
    receiver.answer = lambda _: httpx2.Response(503)
    delays = [
        (await deliverer(client).deliver(envelope(), attempt=n)).retry_delay
        for n in (1, 2)
    ]
    assert delays == [timedelta(seconds=1), timedelta(seconds=2)]


async def test_too_many_requests_retries(
    client: httpx2.AsyncClient, receiver: Receiver
) -> None:
    receiver.answer = lambda _: httpx2.Response(429)
    outcome = await deliverer(client).deliver(envelope(), attempt=1)
    assert outcome.disposition is Disposition.retry
    assert outcome.reason == "HTTP 429"


async def test_last_attempt_is_dead(
    client: httpx2.AsyncClient, receiver: Receiver
) -> None:
    receiver.answer = lambda _: httpx2.Response(500)
    outcome = await deliverer(client).deliver(envelope(), attempt=POLICY.max_attempts)
    assert outcome.disposition is Disposition.dead
    assert outcome.reason == "HTTP 500"


async def test_client_error_is_dead_at_once(
    client: httpx2.AsyncClient, receiver: Receiver
) -> None:
    receiver.answer = lambda _: httpx2.Response(410)
    outcome = await deliverer(client).deliver(envelope(), attempt=1)
    assert outcome.disposition is Disposition.dead
    assert outcome.reason == "HTTP 410"


@pytest.mark.parametrize(
    ("error", "failure"),
    [
        (httpx2.ReadTimeout("slow"), Failure.timeout),
        (httpx2.ConnectError("refused"), Failure.connect_error),
    ],
)
async def test_transport_failures_retry_with_a_fixed_reason(
    client: httpx2.AsyncClient,
    receiver: Receiver,
    error: httpx2.HTTPError,
    failure: Failure,
) -> None:
    def fail(_: httpx2.Request) -> httpx2.Response:
        raise error

    receiver.answer = fail
    outcome = await deliverer(client).deliver(envelope(), attempt=1)
    assert outcome.disposition is Disposition.retry
    assert outcome.reason == failure.value
    assert outcome.sent_bytes == 0


async def test_private_urls_are_allowed_by_default(
    client: httpx2.AsyncClient, receiver: Receiver
) -> None:
    outcome = await deliverer(client).deliver(
        envelope("http://10.0.0.7/hook"), attempt=1
    )
    assert outcome.disposition is Disposition.delivered


@pytest.mark.parametrize(
    "url",
    ["http://10.0.0.7/hook", "http://localhost/hook", "https://internal.example.com/"],
)
async def test_blocking_refuses_private_destinations_without_retry(
    client: httpx2.AsyncClient, receiver: Receiver, url: str
) -> None:
    outcome = await deliverer(client, block_private_urls=True).deliver(
        envelope(url), attempt=1
    )
    assert outcome.disposition is Disposition.dead
    assert outcome.reason == "unsafe url"
    assert receiver.requests == []


def test_backoff_is_capped() -> None:
    assert POLICY.delay_for(10) == timedelta(seconds=3)
