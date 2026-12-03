"""One delivery attempt: sign, POST, and classify it by the policy."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import timedelta

import httpx2

from stafett_worker import __version__
from stafett_worker.envelope import DeliveryEnvelope
from stafett_worker.headers import forwardable
from stafett_worker.policy import (
    Disposition,
    Failure,
    Outcome,
    RetryPolicy,
    is_retryable,
)
from stafett_worker.signing import StandardWebhooksSigner

# To a destination operator this traffic is Stafett, so it says so (ADR 0005).
USER_AGENT = f"Stafett/{__version__} (+https://stafett.dev)"


@dataclass(frozen=True, slots=True)
class Deliverer:
    client: httpx2.AsyncClient
    # None: signing is off, and the caller's headers go out untouched.
    signer: StandardWebhooksSigner | None
    policy: RetryPolicy
    # One total budget per attempt; the client's timeouts only bound each read.
    deadline: timedelta

    async def deliver(self, envelope: DeliveryEnvelope, *, attempt: int) -> Outcome:
        """Run one attempt. ``attempt`` is 1-based within the current cycle.

        A replay starts a new cycle, so it gets the full retry budget again.
        """
        body = envelope.encoded_payload()
        # Defaults fill only what the caller left out (ADR 0005). There is
        # no content-type guess: the caller knows what the payload is.
        headers = {"user-agent": USER_AGENT} | forwardable(envelope.headers)
        if self.signer is not None:
            # Stafett's signature replaces any the caller set (ADR 0003).
            headers |= self.signer.sign_headers(envelope.msg_id, body)
        try:
            async with (
                asyncio.timeout(self.deadline.total_seconds()),
                self.client.stream(
                    "POST", envelope.url, content=body, headers=headers
                ) as response,
            ):
                status = response.status_code
        except httpx2.TimeoutException, TimeoutError:
            return self._failed(Failure.timeout, attempt)
        except httpx2.HTTPError:
            return self._failed(Failure.connect_error, attempt)

        if 200 <= status < 300:
            return Outcome(
                Disposition.delivered, status_code=status, sent_bytes=len(body)
            )
        if is_retryable(status) and attempt < self.policy.max_attempts:
            return Outcome(
                Disposition.retry,
                status_code=status,
                retry_delay=self.policy.delay_for(attempt),
                sent_bytes=len(body),
            )
        return Outcome(Disposition.dead, status_code=status, sent_bytes=len(body))

    def _failed(self, failure: Failure, attempt: int) -> Outcome:
        if attempt < self.policy.max_attempts:
            return Outcome(
                Disposition.retry,
                failure=failure,
                retry_delay=self.policy.delay_for(attempt),
            )
        return Outcome(Disposition.dead, failure=failure)
