"""The delivery request, as it is stored in the queue entry's payload.

Destination, body, forwarded headers, and chain depth are what a delivery
needs and nothing else needs: the dashboard must never render them, and once a
job is delivered they should be gone. Keeping them in pgqueuer's payload gets
both -- the engine deletes the queue row on success, and holds it with the row
when a job fails (``on_failure="hold"``), which is exactly when a replay needs
the request back.

Pydantic owns both directions of the wire format. A queue row outlives the
process that wrote it, so what comes back is untrusted input and gets validated
like any other; unknown keys are dropped so an older writer's extra field
cannot fail a decode.

Validation is strict: ``encode`` is the only thing that writes these rows, so
every field arrives as the type it left as, and a coercion would only ever be
papering over a bug. A quoted ``"2"`` for a hop count is not a hop count.
"""

from __future__ import annotations

from typing import cast

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from stafett.domain.jobs.models import Job


class DeliveryEnvelope(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True)

    url: str
    payload: JsonValue = None
    headers: dict[str, str] = Field(default_factory=dict)
    hop: int = 0

    @classmethod
    def from_job(cls, job: Job) -> DeliveryEnvelope:
        return cls(
            # The domain types a payload as ``object`` so it stays free of
            # Pydantic; everything that reaches here came through
            # EnqueueRequest, which already constrained it to JSON.
            payload=cast(JsonValue, job.payload),
            url=job.url,
            headers=dict(job.headers),
            hop=job.hop,
        )

    def encode(self) -> bytes:
        return self.model_dump_json().encode()

    @classmethod
    def decode(cls, raw: bytes) -> DeliveryEnvelope:
        return cls.model_validate_json(raw)
