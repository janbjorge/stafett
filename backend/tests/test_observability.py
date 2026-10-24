"""Telemetry must not carry what the house rules say is never logged (ADR 0008)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.sdk.trace import TracerProvider
from starlette.requests import Request

from stafett.adapters.observability import (
    EXCLUDED_URLS,
    TOKEN_ENV,
    _drop_request_arguments,
    configure_observability,
)
from stafett.app import create_control_app

# W3C trace context, plus the response-side name OpenTelemetry defines for it.
TRACE_HEADERS = frozenset({"traceparent", "tracestate", "traceresponse", "baggage"})


def login_request() -> Request:
    return Request({"type": "http", "method": "POST", "path": "/login", "headers": []})


def test_a_valid_request_records_none_of_its_arguments() -> None:
    """The login form carries an email and a password."""
    attributes: dict[str, object] = {
        "values": {"email": "someone@example.com", "password": "s3cret"},
        "errors": [],
    }

    assert _drop_request_arguments(login_request(), attributes) == {
        "validation_errors": []
    }


def test_a_rejected_request_records_where_it_failed_but_not_what_it_sent() -> None:
    attributes: dict[str, object] = {
        "values": {},
        "errors": [
            {
                "type": "string_too_long",
                "loc": ["body", "email"],
                "msg": "String should have at most 254 characters",
                "input": "s3cret@example.com",
            }
        ],
    }

    recorded = _drop_request_arguments(login_request(), attributes)

    assert recorded == {"validation_errors": ["body.email: string_too_long"]}
    assert "s3cret" not in repr(recorded)


def test_no_token_means_no_telemetry_at_all(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests, demos and a laptop have no token, and must not pay for the SDK."""
    monkeypatch.delenv(TOKEN_ENV, raising=False)

    assert configure_observability(service_name="stafett-test") is False


def test_the_magic_link_route_is_never_a_span() -> None:
    """Its query string is a live login token (ADR 0008), and a server span
    records the whole URL, which is the one attribute scrubbing leaves alone."""
    assert "/login/verify" in EXCLUDED_URLS


def test_an_instrumented_response_carries_no_trace_headers() -> None:
    """Instrumentation must stay one-way: it reads requests, it writes nothing back."""
    app = create_control_app()
    FastAPIInstrumentor.instrument_app(app, tracer_provider=TracerProvider())

    response = TestClient(app).get("/health")

    assert not TRACE_HEADERS & {name.lower() for name in response.headers}
