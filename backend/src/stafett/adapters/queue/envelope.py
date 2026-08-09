"""The delivery request, as it is stored in the queue entry's payload.

Destination, body, forwarded headers, and chain depth are what a delivery
needs and nothing else needs: the dashboard must never render them, and once a
job is delivered they should be gone. Keeping them in pgqueuer's payload gets
both -- the engine deletes the queue row on success, and holds it with the row
when a job fails (``on_failure="hold"``), which is exactly when a replay needs
the request back.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

import orjson

from stafett.domain.jobs.models import Job


@dataclass(frozen=True, slots=True)
class DeliveryEnvelope:
    url: str
    payload: object = None
    headers: Mapping[str, str] = field(default_factory=dict)
    hop: int = 0

    @classmethod
    def from_job(cls, job: Job) -> DeliveryEnvelope:
        return cls(
            url=job.url,
            payload=job.payload,
            headers=dict(job.headers),
            hop=job.hop,
        )

    def encode(self) -> bytes:
        return orjson.dumps(
            {
                "url": self.url,
                "payload": self.payload,
                "headers": dict(self.headers),
                "hop": self.hop,
            }
        )

    @classmethod
    def decode(cls, raw: bytes) -> DeliveryEnvelope:
        decoded = orjson.loads(raw)
        if not isinstance(decoded, dict):
            raise ValueError("delivery envelope is not a JSON object")
        headers = decoded.get("headers") or {}
        if not isinstance(headers, dict):
            raise ValueError("delivery envelope headers are not a JSON object")
        return cls(
            url=str(decoded["url"]),
            payload=decoded.get("payload"),
            headers={str(key): str(value) for key, value in headers.items()},
            hop=int(decoded.get("hop", 0)),
        )
