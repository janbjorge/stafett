from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from stafett_worker.envelope import DeliveryEnvelope, UnknownEnvelopeVersionError


def make() -> DeliveryEnvelope:
    return DeliveryEnvelope.new(
        url="https://hooks.example.com/orders",
        payload="<order id='42'/>",
        headers={"authorization": "Bearer t"},
    )


def test_round_trips() -> None:
    envelope = make()
    assert DeliveryEnvelope.decode(envelope.encode()) == envelope


def test_writes_version_three() -> None:
    assert json.loads(make().encode())["v"] == 3


def test_the_payload_is_sent_as_given() -> None:
    assert make().encoded_payload() == b"<order id='42'/>"


def test_every_envelope_gets_its_own_msg_id() -> None:
    assert make().msg_id != make().msg_id


@pytest.mark.parametrize("version", [1, 2, 4, "3", True, None])
def test_unknown_version_is_refused(version: object) -> None:
    document = json.loads(make().encode()) | {"v": version}
    with pytest.raises(UnknownEnvelopeVersionError):
        DeliveryEnvelope.decode(json.dumps(document).encode())


def test_missing_version_is_refused() -> None:
    document = json.loads(make().encode())
    del document["v"]
    with pytest.raises(UnknownEnvelopeVersionError):
        DeliveryEnvelope.decode(json.dumps(document).encode())


def test_unknown_keys_are_dropped() -> None:
    envelope = make()
    document = json.loads(envelope.encode()) | {"later": "field"}
    assert DeliveryEnvelope.decode(json.dumps(document).encode()) == envelope


def test_wrong_types_are_refused() -> None:
    document = json.loads(make().encode()) | {"headers": {"x-n": 1}}
    with pytest.raises(ValidationError):
        DeliveryEnvelope.decode(json.dumps(document).encode())
