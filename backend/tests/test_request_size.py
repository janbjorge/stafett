"""Whole-request 2 MiB clip (ADR 0011), enforced in-app since Fly has no knob."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import Message, Receive, Scope, Send

from stafett.adapters.web.middleware import (
    MAX_REQUEST_BYTES,
    RequestSizeLimitMiddleware,
    _content_length,
)
from stafett.app import create_api_app, create_site_app


def test_declared_oversized_body_is_413() -> None:
    client = TestClient(create_api_app())
    filler = b'{"url": "https://example.com/hook", "payload": "'
    body = filler + b"x" * MAX_REQUEST_BYTES + b'"}'
    response = client.post(
        "/enqueue", content=body, headers={"content-type": "application/json"}
    )
    assert response.status_code == 413
    assert "2 MiB" in response.json()["detail"]


def test_chunked_oversized_body_is_cut_off_mid_stream() -> None:
    # No Content-Length: the fast path cannot fire, so the counting path must.
    client = TestClient(create_api_app())

    def chunks() -> Iterator[bytes]:
        for _ in range(3):
            yield b"x" * (1024 * 1024)

    response = client.post(
        "/enqueue", content=chunks(), headers={"content-type": "application/json"}
    )
    assert response.status_code == 413


def test_payload_contract_still_governs_below_the_clip() -> None:
    # 1.2 MiB body: under the 2 MiB process shield, over the 1 MiB payload
    # contract. The schema's 422 must win, proving the layers stay distinct.
    client = TestClient(create_api_app())
    response = client.post(
        "/enqueue",
        json={"url": "https://example.com/hook", "payload": "x" * 1_200_000},
    )
    assert response.status_code == 422


def test_normal_enqueue_is_unaffected() -> None:
    client = TestClient(create_api_app())
    response = client.post("/enqueue", json={"url": "https://example.com/hook"})
    assert response.status_code == 202


def test_site_app_is_clipped_too() -> None:
    client = TestClient(create_site_app())
    response = client.post(
        "/",
        content=b"x" * (MAX_REQUEST_BYTES + 1),
        headers={"content-type": "text/plain"},
    )
    assert response.status_code == 413


# The remaining branches cannot be reached through a FastAPI app: its
# exception handlers render the 413 before the middleware's backstop runs,
# and TestClient always sends a well-formed Content-Length. Drive the
# middleware as a bare ASGI app instead.


def _oversized_receive() -> Receive:
    async def receive() -> Message:
        return {
            "type": "http.request",
            "body": b"x" * (MAX_REQUEST_BYTES + 1),
            "more_body": True,
        }

    return receive


def _collecting_send(sent: list[Message]) -> Send:
    async def send(message: Message) -> None:
        sent.append(message)

    return send


def test_malformed_content_length_falls_back_to_counting() -> None:
    assert _content_length({"headers": [(b"content-length", b"banana")]}) is None


def test_non_http_scope_passes_through() -> None:
    seen: list[str] = []

    async def inner(scope: Scope, receive: Receive, send: Send) -> None:
        seen.append(str(scope["type"]))

    middleware = RequestSizeLimitMiddleware(inner)
    asyncio.run(
        middleware({"type": "lifespan"}, _oversized_receive(), _collecting_send([]))
    )
    assert seen == ["lifespan"]


def test_backstop_sends_413_when_no_handler_catches() -> None:
    # An inner app with no exception handling: the signal escapes to the
    # middleware, which must answer 413 itself.
    async def reads_forever(scope: Scope, receive: Receive, send: Send) -> None:
        while True:
            await receive()

    middleware = RequestSizeLimitMiddleware(reads_forever)
    sent: list[Message] = []
    asyncio.run(
        middleware(
            {"type": "http", "headers": []},
            _oversized_receive(),
            _collecting_send(sent),
        )
    )
    assert sent[0]["type"] == "http.response.start"
    assert sent[0]["status"] == 413


def test_backstop_reraises_once_a_response_has_started() -> None:
    # If the inner app already answered, sending a second response would
    # corrupt the stream; the middleware must let the failure propagate.
    async def responds_then_reads(scope: Scope, receive: Receive, send: Send) -> None:
        await send({"type": "http.response.start", "status": 200, "headers": []})
        while True:
            await receive()

    middleware = RequestSizeLimitMiddleware(responds_then_reads)
    sent: list[Message] = []
    with pytest.raises(StarletteHTTPException) as excinfo:
        asyncio.run(
            middleware(
                {"type": "http", "headers": []},
                _oversized_receive(),
                _collecting_send(sent),
            )
        )
    assert excinfo.value.status_code == 413
    assert [message["type"] for message in sent] == ["http.response.start"]
