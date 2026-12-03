"""The delivery request, stored in pgqueuer's payload column (ADR 0004).

Replicas of different versions share one queue during a rolling upgrade, so
the envelope carries its own version. A version this worker does not know is
dead on its first attempt, never retried forever.

``payload`` is the caller's request body, UTF-8 text sent byte for byte. The
caller owns its encoding. Version 3 dropped the JSON ``payload`` and the
``body`` field of versions 1 and 2; rows written by those are refused.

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

from pydantic import BaseModel, ConfigDict, Field
from pydantic_core import from_json

VERSION: Literal[3] = 3


class UnknownEnvelopeVersionError(Exception):
    def __init__(self, version: object) -> None:
        super().__init__(f"unknown envelope version {version!r}")
        self.version = version


class DeliveryEnvelope(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="ignore")

    v: Literal[3] = VERSION
    msg_id: str
    url: str
    payload: str = ""
    headers: dict[str, str] = Field(default_factory=dict)

    @classmethod
    def new(
        cls, *, url: str, payload: str, headers: dict[str, str]
    ) -> DeliveryEnvelope:
        return cls(msg_id=str(uuid.uuid7()), url=url, payload=payload, headers=headers)

    def encoded_payload(self) -> bytes:
        """The exact bytes a delivery sends, and signs."""
        return self.payload.encode()

    def encode(self) -> bytes:
        return self.model_dump_json().encode()

    @classmethod
    def decode(cls, raw: bytes) -> DeliveryEnvelope:
        document = from_json(raw)
        version = document.get("v") if isinstance(document, dict) else None
        if version != VERSION or isinstance(version, bool):
            raise UnknownEnvelopeVersionError(version)
        return cls.model_validate(document)
