from __future__ import annotations

import orjson
import pytest
from pydantic import ValidationError

from stafett_worker.envelope import DeliveryEnvelope, UnknownEnvelopeVersionError


def make() -> DeliveryEnvelope:
    return DeliveryEnvelope.new(
        url="https://hooks.example.com/orders",
        payload={"order": 42},
        headers={"authorization": "Bearer t"},
    )


def test_round_trips() -> None:
    envelope = make()
    assert DeliveryEnvelope.decode(envelope.encode()) == envelope


def test_writes_version_one() -> None:
    assert orjson.loads(make().encode())["v"] == 1


def test_a_raw_body_writes_version_two_and_round_trips() -> None:
    envelope = DeliveryEnvelope.new(
        url="https://hooks.example.com/orders", body="<order id='42'/>", headers={}
    )
    document = orjson.loads(envelope.encode())
    assert document["v"] == 2
    assert document["body"] == "<order id='42'/>"
    assert DeliveryEnvelope.decode(envelope.encode()) == envelope


def test_version_one_without_a_body_still_decodes() -> None:
    document = {"v": 1, "msg_id": "m", "url": "https://x.example/", "headers": {}}
    assert DeliveryEnvelope.decode(orjson.dumps(document)).body is None


def test_every_envelope_gets_its_own_msg_id() -> None:
    assert make().msg_id != make().msg_id


@pytest.mark.parametrize("version", [3, "1", None])
def test_unknown_version_is_refused(version: object) -> None:
    document = orjson.loads(make().encode()) | {"v": version}
    with pytest.raises(UnknownEnvelopeVersionError):
        DeliveryEnvelope.decode(orjson.dumps(document))


def test_missing_version_is_refused() -> None:
    document = orjson.loads(make().encode())
    del document["v"]
    with pytest.raises(UnknownEnvelopeVersionError):
        DeliveryEnvelope.decode(orjson.dumps(document))


def test_unknown_keys_are_dropped() -> None:
    envelope = make()
    document = orjson.loads(envelope.encode()) | {"later": "field"}
    assert DeliveryEnvelope.decode(orjson.dumps(document)) == envelope


def test_wrong_types_are_refused() -> None:
    document = orjson.loads(make().encode()) | {"headers": {"x-n": 1}}
    with pytest.raises(ValidationError):
        DeliveryEnvelope.decode(orjson.dumps(document))
