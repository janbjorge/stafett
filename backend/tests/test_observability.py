"""Telemetry must not carry what the house rules say is never logged (ADR 0008)."""

from __future__ import annotations

import httpx2
import pytest
from fastapi.testclient import TestClient
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.sdk.trace import TracerProvider
from starlette.requests import Request

from stafett.adapters.http import HttpxCallbackClient, StandardWebhooksSigner
from stafett.adapters.observability import (
    EXCLUDED_URLS,
    TOKEN_ENV,
    _drop_request_arguments,
    configure_observability,
)
from stafett.app import create_api_app
from stafett.domain.jobs.models import TenantId

# W3C trace context, plus the response-side name OpenTelemetry defines for it.
TRACE_HEADERS = frozenset({"traceparent", "tracestate", "traceresponse", "baggage"})


def enqueue_request() -> Request:
    return Request(
        {"type": "http", "method": "POST", "path": "/enqueue", "headers": []}
    )


def test_a_valid_request_records_none_of_its_arguments() -> None:
    """The enqueue body is the destination, the forward headers, and the payload."""
    attributes: dict[str, object] = {
        "values": {
            "body": {
                "url": "https://example.com/in?token=s3cret",
                "headers": {"authorization": "Bearer downstream"},
                "payload": {"email": "someone@example.com"},
            }
        },
        "errors": [],
    }

    assert _drop_request_arguments(enqueue_request(), attributes) == {
        "validation_errors": []
    }


def test_a_rejected_request_records_where_it_failed_but_not_what_it_sent() -> None:
    attributes: dict[str, object] = {
        "values": {},
        "errors": [
            {
                "type": "url_scheme",
                "loc": ["body", "url"],
                "msg": "URL scheme should be 'https'",
                "input": "http://example.com/in?token=s3cret",
            }
        ],
    }

    recorded = _drop_request_arguments(enqueue_request(), attributes)

    assert recorded == {"validation_errors": ["body.url: url_scheme"]}
    assert "s3cret" not in repr(recorded)


def test_no_token_means_no_telemetry_at_all(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests, demos and a laptop have no token, and must not pay for the SDK."""
    monkeypatch.delenv(TOKEN_ENV, raising=False)

    assert configure_observability(service_name="stafett-test") is False


def test_the_magic_link_route_is_never_a_span() -> None:
    """Its query string is a live login token (ADR 0008), and a server span
    records the whole URL, which is the one attribute scrubbing leaves alone."""
    assert "/login/verify" in EXCLUDED_URLS


async def test_a_delivery_carries_no_trace_headers_to_the_destination() -> None:
    """Trace and span ids are internal. A destination is a third party."""
    sent: dict[str, str] = {}

    def handler(request: httpx2.Request) -> httpx2.Response:
        sent.update(dict(request.headers))
        return httpx2.Response(200)

    provider = TracerProvider()
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler)) as http:
        client = HttpxCallbackClient(
            http,
            StandardWebhooksSigner.from_secret(
                "whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw"
            ),
        )
        with provider.get_tracer("test").start_as_current_span("delivery"):
            await client.post(
                "https://hooks.example.com/in",
                payload={},
                headers={},
                msg_id="job_1",
                tenant_id=TenantId("ten_0123456789ab"),
            )

    assert not TRACE_HEADERS & sent.keys()


def test_an_instrumented_response_carries_no_trace_headers() -> None:
    """Instrumentation must stay one-way: it reads requests, it writes nothing back."""
    app = create_api_app()
    FastAPIInstrumentor.instrument_app(app, tracer_provider=TracerProvider())

    response = TestClient(app).get("/health")

    assert not TRACE_HEADERS & {name.lower() for name in response.headers}
