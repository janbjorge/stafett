from __future__ import annotations

import pytest
from pydantic import ValidationError

from stafett.adapters.queue.envelope import DeliveryEnvelope
from stafett.domain.jobs.models import Job, TenantId


def test_envelope_round_trips_a_job() -> None:
    job = Job(
        tenant_id=TenantId("ten_000000000000"),
        url="https://customer.example/jobs",
        payload={"order_id": "o-123", "lines": [1, 2, None]},
        headers={"x-custom": "1"},
        hop=2,
    )

    decoded = DeliveryEnvelope.decode(DeliveryEnvelope.from_job(job).encode())

    assert decoded == DeliveryEnvelope.from_job(job)
    assert decoded.payload == {"order_id": "o-123", "lines": [1, 2, None]}
    assert decoded.headers == {"x-custom": "1"}
    assert decoded.hop == 2


def test_envelope_defaults_what_a_minimal_row_leaves_out() -> None:
    decoded = DeliveryEnvelope.decode(b'{"url": "https://customer.example/jobs"}')

    assert decoded.payload is None
    assert decoded.headers == {}
    assert decoded.hop == 0


def test_envelope_ignores_a_field_it_does_not_know() -> None:
    """An older writer's extra key must not fail the decode."""
    decoded = DeliveryEnvelope.decode(
        b'{"url": "https://customer.example/jobs", "retired_field": 1}'
    )

    assert decoded.url == "https://customer.example/jobs"


@pytest.mark.parametrize(
    "raw",
    [
        pytest.param(b'{"url": "https://x", "hop": "2"}', id="hop-as-string"),
        pytest.param(b'{"url": "https://x", "hop": 2.0}', id="hop-as-float"),
        pytest.param(b'{"url": "https://x", "headers": {"a": 1}}', id="header-int"),
        pytest.param(b'{"url": "https://x", "headers": null}', id="headers-null"),
        pytest.param(b'{"url": 123}', id="url-as-int"),
        pytest.param(b'{"hop": 1}', id="no-url"),
        pytest.param(b"[]", id="not-an-object"),
        pytest.param(b"not json", id="not-json"),
    ],
)
def test_envelope_decodes_strictly(raw: bytes) -> None:
    """encode() writes these rows, so nothing here should need coercing.

    ValidationError subclasses ValueError, which is what the worker's failure
    path is written against.
    """
    with pytest.raises(ValidationError):
        DeliveryEnvelope.decode(raw)

    with pytest.raises(ValueError):
        DeliveryEnvelope.decode(raw)


def test_envelope_is_frozen() -> None:
    envelope = DeliveryEnvelope(url="https://customer.example/jobs")

    # Through setattr: assigning directly is also a static error, which is the
    # point, and this test is about the runtime guarantee.
    with pytest.raises(ValidationError):
        setattr(envelope, "url", "https://elsewhere.example/jobs")
