"""One delivery attempt, and what the retry policy makes of it (ADR 0003)."""

from __future__ import annotations

import enum
from dataclasses import dataclass
from datetime import timedelta

import httpx2
import orjson

from stafett_worker import __version__
from stafett_worker.envelope import DeliveryEnvelope
from stafett_worker.headers import forwardable
from stafett_worker.signing import StandardWebhooksSigner
from stafett_worker.url_safety import ResolveIps, UnsafeUrlError, assert_public_url

# To a destination operator this traffic is Stafett, so it says so (ADR 0005).
USER_AGENT = f"Stafett/{__version__} (+https://stafett.dev)"


class Disposition(enum.StrEnum):
    delivered = "delivered"
    retry = "retry"
    dead = "dead"


class Failure(enum.StrEnum):
    """Why an attempt never got an HTTP status. The value is the reason string."""

    timeout = "timeout"
    connect_error = "connect error"
    unsafe_url = "unsafe url"
    unknown_envelope_version = "unknown envelope version"


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    max_attempts: int = 5
    initial_delay: timedelta = timedelta(seconds=1)
    max_delay: timedelta = timedelta(minutes=5)
    multiplier: float = 2.0

    def delay_for(self, attempt: int) -> timedelta:
        if attempt < 1:
            raise ValueError("attempt must be at least 1")
        return min(
            self.initial_delay * (self.multiplier ** (attempt - 1)),
            self.max_delay,
        )


@dataclass(frozen=True, slots=True)
class Outcome:
    disposition: Disposition
    status_code: int | None = None
    failure: Failure | None = None
    retry_delay: timedelta | None = None
    # Body bytes this attempt put on the wire; 0 when it never left. E3's
    # usage meter counts these.
    sent_bytes: int = 0

    @property
    def reason(self) -> str:
        """The fixed string ``pgqueuer_log``, ``pgq``, and the API show."""
        if self.failure is not None:
            return self.failure.value
        return f"HTTP {self.status_code}"


class DeliveryDeadError(Exception):
    """A job is out of attempts and belongs in the dead-letter queue.

    Raised out of the entrypoint: with ``on_failure="hold"`` pgqueuer parks
    the job as ``failed`` with its request intact, which is what a replay
    needs. Returning normally would tell pgqueuer the delivery succeeded.
    """

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def is_retryable(status_code: int | None) -> bool:
    return status_code is None or status_code == 429 or 500 <= status_code < 600


@dataclass(frozen=True, slots=True)
class Deliverer:
    client: httpx2.AsyncClient
    signer: StandardWebhooksSigner
    policy: RetryPolicy
    block_private_urls: bool = False
    resolve: ResolveIps | None = None

    async def deliver(self, envelope: DeliveryEnvelope, *, attempt: int) -> Outcome:
        """Run one attempt. ``attempt`` is 1-based within the current cycle.

        A replay starts a new cycle, so it gets the full retry budget again.
        """
        if self.block_private_urls:
            try:
                await assert_public_url(envelope.url, resolve=self.resolve)
            except UnsafeUrlError:
                # Never retry into a network the operator has ruled out.
                return Outcome(Disposition.dead, failure=Failure.unsafe_url)

        body = orjson.dumps(envelope.payload)
        headers = {
            **{
                name.lower(): value
                for name, value in forwardable(envelope.headers).items()
            },
            "content-type": "application/json",
            "user-agent": USER_AGENT,
            **self.signer.sign_headers(envelope.msg_id, body),
        }
        try:
            response = await self.client.post(
                envelope.url, content=body, headers=headers
            )
        except httpx2.TimeoutException:
            return self._failed(Failure.timeout, attempt)
        except httpx2.HTTPError:
            return self._failed(Failure.connect_error, attempt)

        status = response.status_code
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
