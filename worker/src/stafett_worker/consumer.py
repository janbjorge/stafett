"""The pgqueuer entrypoint that turns a queue row into a delivery attempt."""

from __future__ import annotations

import logging

from pgqueuer import Job, PgQueuer, RetryRequested

from stafett_worker.delivery import Deliverer
from stafett_worker.envelope import DeliveryEnvelope, UnknownEnvelopeVersionError
from stafett_worker.jobs import DELIVERY_ENTRYPOINT
from stafett_worker.policy import DeliveryDeadError, Disposition, Failure, Outcome
from stafett_worker.usage import UsageMeter

_log = logging.getLogger(__name__)


def register_delivery(
    pgqueuer: PgQueuer, deliverer: Deliverer, meter: UsageMeter
) -> None:
    # No concurrency_limit: pgqueuer enforces that one across every replica,
    # so it would cap the whole install. The per-process cap is set on run().
    @pgqueuer.entrypoint(DELIVERY_ENTRYPOINT, on_failure="hold")
    async def deliver(job: Job) -> None:
        if job.payload is None:
            meter.record(Outcome(Disposition.dead))
            raise DeliveryDeadError("missing envelope")
        try:
            envelope = DeliveryEnvelope.decode(job.payload)
        except UnknownEnvelopeVersionError as exc:
            # A newer replica wrote it. Retrying cannot help this replica, and
            # held, the job is replayable once every replica is upgraded.
            meter.record(
                Outcome(Disposition.dead, failure=Failure.unknown_envelope_version)
            )
            raise DeliveryDeadError(Failure.unknown_envelope_version.value) from exc

        # pgqueuer's own counter, which a requeue resets: a replay is an
        # operator granting a fresh retry budget. 1-based for this attempt.
        outcome = await deliverer.deliver(envelope, attempt=job.attempts + 1)
        meter.record(outcome)
        _log.info(
            "delivery attempt",
            extra={
                "job_id": job.id,
                "disposition": outcome.disposition.value,
                "reason": outcome.reason,
            },
        )
        if outcome.disposition is Disposition.retry:
            if outcome.retry_delay is None:
                raise RuntimeError("retry outcome has no delay")
            raise RetryRequested(delay=outcome.retry_delay, reason=outcome.reason)
        if outcome.disposition is Disposition.dead:
            raise DeliveryDeadError(outcome.reason)
