"""Job application services: input-port implementations and units of work."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta
from time import perf_counter_ns

from stafett.domain.jobs.delivery import (
    DeliveryDisposition,
    DeliveryOutcome,
    RetryPolicy,
    is_retryable,
)
from stafett.domain.jobs.errors import (
    CallbackDeliveryError,
    JobNotFoundError,
    JobNotReplayableError,
    UnsafeUrlError,
)
from stafett.domain.jobs.models import (
    HOP_HEADER,
    EnqueueJob,
    Job,
    JobId,
    JobStatus,
    TenantId,
    utcnow,
)
from stafett.domain.jobs.ports.output import (
    CallbackClientPort,
    QueueBackend,
    UsageMeterPort,
)
from stafett.domain.jobs.url_safety import assert_safe_url
from stafett.domain.jobs.views import JobState


@dataclass(frozen=True, slots=True)
class JobService:
    queue: QueueBackend

    async def enqueue(self, tenant_id: TenantId, command: EnqueueJob) -> Job:
        await assert_safe_url(command.url)
        job = Job(
            tenant_id=tenant_id,
            url=command.url,
            payload=command.payload,
            headers=dict(command.headers),
            execute_after=utcnow() + timedelta(seconds=command.delay_seconds),
            priority=command.priority,
            dedupe_key=command.dedupe_key,
            hop=command.hop,
        )
        await self.queue.enqueue(job)
        return job

    async def get(self, tenant_id: TenantId, job_id: JobId) -> JobState:
        state = await self.queue.get(tenant_id, job_id)
        if state is None:
            raise JobNotFoundError(job_id)
        return state

    async def delete(self, tenant_id: TenantId, job_id: JobId) -> bool:
        """Best-effort cancel. ``True`` if canceled; ``False`` if already started."""
        return await self.queue.cancel(tenant_id, job_id)


@dataclass(frozen=True, slots=True)
class ReplayService:
    """Return dead-lettered jobs to the queue.

    Replay is the exit from the dead-letter queue: a job that exhausted its
    retries is deliberately given another delivery cycle, usually after the
    operator has fixed the endpoint. Delivery remains at-least-once, so a
    replayed job can reach a consumer that already saw it — consumers must be
    idempotent.
    """

    queue: QueueBackend

    async def replay(self, tenant_id: TenantId, job_id: JobId) -> JobState:
        state = await self.queue.get(tenant_id, job_id)
        if state is None:
            raise JobNotFoundError(job_id)
        if not state.is_replayable:
            raise JobNotReplayableError(job_id)
        await self.queue.requeue(job_id)
        return state

    async def replay_many(
        self, tenant_id: TenantId, job_ids: Sequence[JobId]
    ) -> ReplayReport:
        """Replay a selection, reporting per-job outcomes.

        One unreplayable job must not abort the rest of a bulk selection: the
        list an operator submits can go stale between render and submit.
        """
        replayed: list[JobId] = []
        skipped: list[JobId] = []
        for job_id in job_ids:
            try:
                await self.replay(tenant_id, job_id)
            except JobNotFoundError, JobNotReplayableError:
                skipped.append(job_id)
            else:
                replayed.append(job_id)
        return ReplayReport(replayed=tuple(replayed), skipped=tuple(skipped))


@dataclass(frozen=True, slots=True)
class ReplayReport:
    replayed: Sequence[JobId] = ()
    skipped: Sequence[JobId] = ()


@dataclass(frozen=True, slots=True)
class DeliveryService:
    queue: QueueBackend
    callbacks: CallbackClientPort
    policy: RetryPolicy
    # Usage meter (ADR 0039). Optional because the in-memory app and most tests
    # have nothing to bill; wired for every Postgres deployment. Which month
    # the count lands in is the meter's own business, not delivery's.
    meter: UsageMeterPort | None = None

    async def deliver(self, job: Job) -> DeliveryOutcome:
        started_at = perf_counter_ns()
        error: str | None
        try:
            # Re-check at delivery time so a host that rebound to a private IP
            # after enqueue cannot be called.
            await assert_safe_url(job.url)
            result = await self.callbacks.post(
                job.url,
                # The hop header rides after the user's headers so it cannot
                # be shadowed; reserved prefixes are also rejected at enqueue.
                payload=job.payload,
                headers={**job.headers, HOP_HEADER: str(job.hop)},
                msg_id=str(job.id),
                tenant_id=job.tenant_id,
            )
        except UnsafeUrlError as exc:
            status_code = None
            response_snippet = None
            error = exc.reason
            delivered_bytes = 0
            # Never retry into an unsafe network.
            force_dead = True
        except CallbackDeliveryError as exc:
            status_code = None
            response_snippet = None
            error = exc.reason
            delivered_bytes = 0
            force_dead = False
        else:
            status_code = result.status_code
            response_snippet = result.body_snippet
            error = None
            delivered_bytes = result.request_bytes
            force_dead = False

        if force_dead:
            disposition = DeliveryDisposition.dead
            retry_delay = None
            status = JobStatus.dead
        elif status_code is not None and 200 <= status_code < 300:
            disposition = DeliveryDisposition.delivered
            retry_delay = None
            status = JobStatus.delivered
        elif (
            is_retryable(status_code) and job.cycle_attempts < self.policy.max_attempts
        ):
            disposition = DeliveryDisposition.retry
            retry_delay = self.policy.delay_for(job.cycle_attempts)
            status = JobStatus.retrying
        else:
            disposition = DeliveryDisposition.dead
            retry_delay = None
            status = JobStatus.dead

        outcome = DeliveryOutcome(
            disposition=disposition,
            attempt=job.attempts,
            status_code=status_code,
            error=error,
            latency_ms=(perf_counter_ns() - started_at) // 1_000_000,
            response_snippet=response_snippet,
            retry_delay=retry_delay,
            delivered_bytes=delivered_bytes,
        )
        await self.queue.record_attempt(job, status=status, outcome=outcome)
        if self.meter is not None:
            # After the attempt is recorded, and outside its transaction: a
            # meter that failed to write must not cost us the delivery record,
            # and the counter is allowed to undercount (ADR 0039).
            await self.meter.record_attempt(
                job.tenant_id, delivered_bytes=outcome.delivered_bytes
            )
        return outcome
