"""The delivery request, stored in pgqueuer's payload column (ADR 0004).

Replicas of different versions share one queue during a rolling upgrade, so
the envelope carries its own version. A version this worker does not know is
dead on its first attempt, never retried forever.

Version 2 adds ``body``, text sent byte for byte instead of the JSON
``payload``. An envelope without one is still written as version 1: a
version-1 reader drops unknown keys, so it would send ``null`` where the
body should be, and a version it refuses is the safe failure.

``msg_id`` is minted at enqueue and sent as ``webhook-id``. It is a UUID, not
the engine's job id: engine ids restart per database, and two installs (or a
reinstalled schema) posting to one receiver would collide in its dedupe store
and lose deliveries (ADR 0003).

A queue row outlives the process that wrote it, so decoding validates it like
any other input. Unknown keys are dropped, so an older reader ignores a field
a newer writer added within the same version.
"""

from __future__ import annotations

import uuid
from typing import Literal

import orjson
from pydantic import BaseModel, ConfigDict, Field, JsonValue

VERSIONS = (1, 2)


class UnknownEnvelopeVersionError(Exception):
    def __init__(self, version: object) -> None:
        super().__init__(f"unknown envelope version {version!r}")
        self.version = version


class DeliveryEnvelope(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="ignore")

    v: Literal[1, 2] = 1
    msg_id: str
    url: str
    payload: JsonValue = None
    body: str | None = None
    headers: dict[str, str] = Field(default_factory=dict)

    @classmethod
    def new(
        cls,
        *,
        url: str,
        headers: dict[str, str],
        payload: JsonValue = None,
        body: str | None = None,
    ) -> DeliveryEnvelope:
        return cls(
            v=1 if body is None else 2,
            msg_id=str(uuid.uuid7()),
            url=url,
            payload=payload,
            body=body,
            headers=headers,
        )

    def encoded_body(self) -> bytes:
        """The exact bytes a delivery sends, and signs."""
        if self.body is not None:
            return self.body.encode()
        return orjson.dumps(self.payload)

    def encode(self) -> bytes:
        # Version 1 has no body key; leaving it out keeps those rows exactly
        # what a version-1 worker wrote.
        return self.model_dump_json(exclude={"body"} if self.v == 1 else None).encode()

    @classmethod
    def decode(cls, raw: bytes) -> DeliveryEnvelope:
        document = orjson.loads(raw)
        version = document.get("v") if isinstance(document, dict) else None
        if version not in VERSIONS or isinstance(version, bool):
            raise UnknownEnvelopeVersionError(version)
        return cls.model_validate(document)
