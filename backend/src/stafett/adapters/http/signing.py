"""Standard Webhooks HMAC signing (ADR 0016).

Uses the official ``standardwebhooks`` library — no hand-rolled crypto.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from math import floor

from standardwebhooks.webhooks import Webhook


@dataclass(frozen=True, slots=True)
class StandardWebhooksSigner:
    """Produce ``webhook-id`` / ``webhook-timestamp`` / ``webhook-signature``."""

    _webhook: Webhook

    @classmethod
    def from_secret(cls, secret: str) -> StandardWebhooksSigner:
        return cls(_webhook=Webhook(secret))

    def sign_headers(
        self,
        msg_id: str,
        body: bytes,
        *,
        timestamp: datetime | None = None,
    ) -> dict[str, str]:
        ts = timestamp or datetime.now(UTC)
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=UTC)
        else:
            ts = ts.astimezone(UTC)
        timestamp_str = str(floor(ts.timestamp()))
        signature = self._webhook.sign(
            msg_id=msg_id,
            timestamp=ts,
            data=body.decode("utf-8"),
        )
        return {
            "webhook-id": msg_id,
            "webhook-timestamp": timestamp_str,
            "webhook-signature": signature,
        }
