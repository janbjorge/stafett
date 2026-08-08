"""Standard Webhooks signing — golden vectors + edge cases.

These must stay rock-solid: consumers verify with third-party libraries, and a
drift in body encoding or header merge breaks every callback.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import httpx2
import orjson
import pytest
from standardwebhooks.webhooks import (
    EmptyWebhookSecretError,
    Webhook,
    WebhookVerificationError,
)

from stafett.adapters.http import (
    HttpxCallbackClient,
    StandardWebhooksSigner,
    TenantFingerprint,
)
from stafett.adapters.queue import InMemoryBackend, InMemoryDeliveryLog, PollingWorker
from stafett.domain.jobs import DeliveryService, Job, JobStatus, RetryPolicy, TenantId

# Official Standard Webhooks Python golden vector
# (libraries/python/tests/test_webhooks.py::test_sign_function).
GOLDEN_SECRET = "whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw"
GOLDEN_MSG_ID = "msg_p5jXN8AQM9LWM0D4loKWxJek"
GOLDEN_TIMESTAMP = datetime.fromtimestamp(1614265330, tz=UTC)
GOLDEN_PAYLOAD = '{"test": 2432232314}'
GOLDEN_SIGNATURE = "v1,g0hM9SsE+OTPJTGt/tmIKtSyZlE3uFJELVlNIOLJ1OE="

TENANT = TenantId("t1")
SIGNER = StandardWebhooksSigner.from_secret(GOLDEN_SECRET)
FINGERPRINTER = TenantFingerprint.from_secret(GOLDEN_SECRET)


def _capture_transport(captured: list[httpx2.Request]) -> httpx2.MockTransport:
    def handler(request: httpx2.Request) -> httpx2.Response:
        captured.append(request)
        return httpx2.Response(200)

    return httpx2.MockTransport(handler)


def _verify(request: httpx2.Request) -> None:
    Webhook(GOLDEN_SECRET).verify(
        request.content,
        {
            "webhook-id": request.headers["webhook-id"],
            "webhook-timestamp": request.headers["webhook-timestamp"],
            "webhook-signature": request.headers["webhook-signature"],
        },
    )


# --- Golden / interoperability -------------------------------------------------


def test_golden_sign_matches_standard_webhooks_vector() -> None:
    headers = SIGNER.sign_headers(
        GOLDEN_MSG_ID,
        GOLDEN_PAYLOAD.encode(),
        timestamp=GOLDEN_TIMESTAMP,
    )
    assert headers == {
        "webhook-id": GOLDEN_MSG_ID,
        "webhook-timestamp": "1614265330",
        "webhook-signature": GOLDEN_SIGNATURE,
    }
    assert (
        Webhook(GOLDEN_SECRET).sign(
            msg_id=GOLDEN_MSG_ID,
            timestamp=GOLDEN_TIMESTAMP,
            data=GOLDEN_PAYLOAD,
        )
        == GOLDEN_SIGNATURE
    )


def test_fresh_signature_verifies_with_official_library() -> None:
    body = GOLDEN_PAYLOAD.encode()
    headers = SIGNER.sign_headers(GOLDEN_MSG_ID, body)
    assert Webhook(GOLDEN_SECRET).verify(body, headers) == {"test": 2432232314}


def test_secret_without_whsec_prefix_produces_same_signature() -> None:
    bare = GOLDEN_SECRET.removeprefix("whsec_")
    bare_signer = StandardWebhooksSigner.from_secret(bare)
    assert bare_signer.sign_headers(
        GOLDEN_MSG_ID,
        GOLDEN_PAYLOAD.encode(),
        timestamp=GOLDEN_TIMESTAMP,
    ) == SIGNER.sign_headers(
        GOLDEN_MSG_ID,
        GOLDEN_PAYLOAD.encode(),
        timestamp=GOLDEN_TIMESTAMP,
    )


def test_empty_secret_is_rejected() -> None:
    with pytest.raises(EmptyWebhookSecretError):
        StandardWebhooksSigner.from_secret("")
    with pytest.raises(EmptyWebhookSecretError):
        StandardWebhooksSigner.from_secret("whsec_")


# --- Timestamp edge cases -----------------------------------------------------


def test_naive_timestamp_treated_as_utc() -> None:
    naive = GOLDEN_TIMESTAMP.replace(tzinfo=None)
    aware = naive.replace(tzinfo=UTC)
    assert SIGNER.sign_headers(
        GOLDEN_MSG_ID, GOLDEN_PAYLOAD.encode(), timestamp=naive
    ) == SIGNER.sign_headers(GOLDEN_MSG_ID, GOLDEN_PAYLOAD.encode(), timestamp=aware)
    assert (
        SIGNER.sign_headers(GOLDEN_MSG_ID, GOLDEN_PAYLOAD.encode(), timestamp=naive)[
            "webhook-signature"
        ]
        == GOLDEN_SIGNATURE
    )


def test_non_utc_timezone_converted_before_signing() -> None:
    # Same instant as GOLDEN_TIMESTAMP, expressed as UTC-5.
    eastern = timezone(timedelta(hours=-5))
    local = GOLDEN_TIMESTAMP.astimezone(eastern)
    headers = SIGNER.sign_headers(
        GOLDEN_MSG_ID, GOLDEN_PAYLOAD.encode(), timestamp=local
    )
    assert headers["webhook-timestamp"] == "1614265330"
    assert headers["webhook-signature"] == GOLDEN_SIGNATURE


def test_different_timestamps_produce_different_signatures() -> None:
    body = GOLDEN_PAYLOAD.encode()
    first = SIGNER.sign_headers(GOLDEN_MSG_ID, body, timestamp=GOLDEN_TIMESTAMP)
    second = SIGNER.sign_headers(
        GOLDEN_MSG_ID, body, timestamp=GOLDEN_TIMESTAMP + timedelta(seconds=1)
    )
    assert first["webhook-timestamp"] != second["webhook-timestamp"]
    assert first["webhook-signature"] != second["webhook-signature"]


# --- Negative verification ----------------------------------------------------


def test_tampered_body_fails_verification() -> None:
    body = GOLDEN_PAYLOAD.encode()
    headers = SIGNER.sign_headers(GOLDEN_MSG_ID, body)
    with pytest.raises(WebhookVerificationError):
        Webhook(GOLDEN_SECRET).verify(b'{"test": 0}', headers)


def test_wrong_secret_fails_verification() -> None:
    body = GOLDEN_PAYLOAD.encode()
    headers = SIGNER.sign_headers(GOLDEN_MSG_ID, body)
    with pytest.raises(WebhookVerificationError):
        Webhook("whsec_AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA").verify(body, headers)


def test_mutated_signature_fails_verification() -> None:
    body = GOLDEN_PAYLOAD.encode()
    headers = SIGNER.sign_headers(GOLDEN_MSG_ID, body)
    bad = {
        **headers,
        "webhook-signature": "v1,AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
    }
    with pytest.raises(WebhookVerificationError):
        Webhook(GOLDEN_SECRET).verify(body, bad)


def test_mutated_msg_id_fails_verification() -> None:
    body = GOLDEN_PAYLOAD.encode()
    headers = SIGNER.sign_headers(GOLDEN_MSG_ID, body)
    bad = {**headers, "webhook-id": "msg_tampered"}
    with pytest.raises(WebhookVerificationError):
        Webhook(GOLDEN_SECRET).verify(body, bad)


def test_mutated_timestamp_fails_verification() -> None:
    body = GOLDEN_PAYLOAD.encode()
    headers = SIGNER.sign_headers(GOLDEN_MSG_ID, body)
    # Keep timestamp inside the 5-minute verify window but not the signed value.
    bad_ts = str(int(headers["webhook-timestamp"]) + 1)
    bad = {**headers, "webhook-timestamp": bad_ts}
    with pytest.raises(WebhookVerificationError):
        Webhook(GOLDEN_SECRET).verify(body, bad)


def test_whitespace_drift_in_body_fails_verification() -> None:
    """Signatures are byte-exact; pretty-printed JSON must not verify."""
    compact = orjson.dumps({"test": 2432232314})
    headers = SIGNER.sign_headers(GOLDEN_MSG_ID, compact)
    pretty = b'{\n  "test": 2432232314\n}'
    with pytest.raises(WebhookVerificationError):
        Webhook(GOLDEN_SECRET).verify(pretty, headers)


# --- Outbound delivery path ---------------------------------------------------


async def test_delivery_signs_body_and_overrides_spoofed_headers() -> None:
    captured: list[httpx2.Request] = []

    job = Job(
        tenant_id=TENANT,
        url="https://example.com/hook",
        payload={"test": 2432232314},
        headers={
            "webhook-id": "spoofed-id",
            "webhook-timestamp": "1",
            "webhook-signature": "v1,spoofed",
            "content-type": "text/plain",
            "X-Custom": "keep",
        },
    )
    backend = InMemoryBackend()
    await backend.enqueue(job)

    async with httpx2.AsyncClient(transport=_capture_transport(captured)) as client:
        delivery = DeliveryService(
            backend,
            HttpxCallbackClient(client, SIGNER, FINGERPRINTER),
            RetryPolicy(),
            InMemoryDeliveryLog(),
        )
        await PollingWorker(backend, delivery).poll_once()

    assert len(captured) == 1
    request = captured[0]
    assert request.content == orjson.dumps({"test": 2432232314})
    assert request.headers["content-type"] == "application/json"
    assert request.headers["x-custom"] == "keep"
    assert request.headers["webhook-id"] == str(job.id)
    assert request.headers["webhook-id"] != "spoofed-id"
    assert request.headers["webhook-timestamp"] != "1"
    assert request.headers["webhook-signature"] != "v1,spoofed"
    _verify(request)


@pytest.mark.parametrize(
    ("payload", "expected_body"),
    [
        (None, b"null"),
        ({}, b"{}"),
        ([], b"[]"),
        (0, b"0"),
        ("", b'""'),
        ({"nested": {"a": [1, 2]}}, orjson.dumps({"nested": {"a": [1, 2]}})),
    ],
)
async def test_delivery_signs_edge_case_payloads(
    payload: object, expected_body: bytes
) -> None:
    captured: list[httpx2.Request] = []

    async with httpx2.AsyncClient(transport=_capture_transport(captured)) as client:
        await HttpxCallbackClient(client, SIGNER, FINGERPRINTER).post(
            "https://example.com/hook",
            payload=payload,
            headers={},
            msg_id="msg_edge",
            tenant_id=TENANT,
        )

    assert captured[0].content == expected_body
    assert captured[0].headers["webhook-id"] == "msg_edge"
    _verify(captured[0])


async def test_webhook_id_stable_across_retry_attempts() -> None:
    captured: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        captured.append(request)
        return httpx2.Response(503)

    job = Job(
        tenant_id=TENANT,
        url="https://example.com/flaky",
        payload={"n": 1},
    )
    backend = InMemoryBackend()
    await backend.enqueue(job)

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler)) as client:
        delivery = DeliveryService(
            backend,
            HttpxCallbackClient(client, SIGNER, FINGERPRINTER),
            RetryPolicy(max_attempts=3),
            InMemoryDeliveryLog(),
        )
        await PollingWorker(backend, delivery).poll_once()
        got = await backend.get(TENANT, job.id)
        assert got is not None
        assert got.status is JobStatus.retrying
        await delivery.deliver(
            Job(
                tenant_id=got.tenant_id,
                url=got.url,
                payload=got.payload,
                headers=got.headers,
                id=got.id,
                status=JobStatus.delivering,
                attempts=2,
            )
        )

    assert len(captured) == 2
    assert [r.headers["webhook-id"] for r in captured] == [
        str(job.id),
        str(job.id),
    ]
    assert captured[0].content == captured[1].content == orjson.dumps({"n": 1})
    for request in captured:
        _verify(request)


async def test_signed_body_is_exactly_orjson_bytes() -> None:
    """Guard against regressing to json= which can diverge from orjson."""
    captured: list[httpx2.Request] = []
    payload = {"z": 1, "a": True, "n": None}

    async with httpx2.AsyncClient(transport=_capture_transport(captured)) as client:
        await HttpxCallbackClient(client, SIGNER, FINGERPRINTER).post(
            "https://example.com/hook",
            payload=payload,
            headers={},
            msg_id="msg_orjson",
            tenant_id=TENANT,
        )

    assert captured[0].content == orjson.dumps(payload)
    # Spaced / reordered JSON is a different byte string and must not be sent.
    assert captured[0].content != b'{"z": 1, "a": true, "n": null}'
    _verify(captured[0])
