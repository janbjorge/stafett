"""Live job-change feed shared by the dashboard and the API.

The API and the delivery worker run as separate processes, so an in-process
event bus would never observe worker-side status transitions. Postgres is the
only place that sees every writer, so the change feed originates from a trigger
there (see ``migrations/0001_schema.sql``) and arrives over LISTEN/NOTIFY.

One listener connection serves every subscriber: the broker fans a notification
out to per-subscriber queues. Both the dashboard stream (``adapters.web.routes``)
and the per-job API stream (``adapters.api.jobs``) read from it. The connection
must be direct and non-pooled — pgbouncer transaction pooling silently breaks
listeners — which is what ``Settings.listener_dsn`` is for.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import asyncpg
from pydantic import BaseModel, ConfigDict, ValidationError

from stafett.domain.jobs.models import JobId, TenantId

CHANNEL = "stafett_jobs"

# Wire media type for every stream fed from here. Shared because two places
# outside this module have to agree on it: the API negotiates on it, and the gzip
# middleware refuses to compress a request that asks for it.
SSE_MEDIA_TYPE = "text/event-stream"

# Bounded so a browser that stops reading cannot grow a queue without limit.
# Overflow is safe to drop: subscribers use these as a hint to refresh, so
# coalescing bursts into one wake-up is the desired behaviour under load.
SUBSCRIBER_BACKLOG = 16


class JobChanged(BaseModel):
    """A job moved. Identifiers only, deliberately.

    Both subscribers re-read committed state when woken, so a status on the
    wire would only be a second version of the truth that could race the write
    it describes. Status also no longer lives on the row the trigger sees: the
    queue engine owns it.

    This is also the NOTIFY payload's shape, so the trigger's JSON validates
    straight into it rather than through a hand-written parse. Strictly: the
    trigger builds both fields from typed columns, so anything that needs
    coercing to fit did not come from the trigger.
    """

    model_config = ConfigDict(frozen=True, strict=True)

    tenant_id: TenantId
    # Which job moved. The dashboard only needs the tenant, but a per-job API
    # stream has to ignore every other job in the same tenant.
    job_id: JobId


class JobEventBroker:
    """Fan Postgres job notifications out to SSE subscribers."""

    def __init__(self) -> None:
        self._subscribers: set[asyncio.Queue[JobChanged]] = set()

    def publish(self, event: JobChanged) -> None:
        for queue in self._subscribers:
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                # A slow reader already has a refresh pending; dropping this
                # one loses no information.
                pass

    @asynccontextmanager
    async def subscribe(self) -> AsyncIterator[asyncio.Queue[JobChanged]]:
        queue: asyncio.Queue[JobChanged] = asyncio.Queue(SUBSCRIBER_BACKLOG)
        self._subscribers.add(queue)
        try:
            yield queue
        finally:
            self._subscribers.discard(queue)

    @property
    def subscriber_count(self) -> int:
        return len(self._subscribers)

    def handle_notification(
        self,
        _connection: object,
        _pid: int,
        _channel: str,
        payload: object,
    ) -> None:
        """asyncpg listener callback. Malformed payloads are ignored."""
        if not isinstance(payload, str | bytes):
            return
        try:
            event = JobChanged.model_validate_json(payload)
        except ValidationError:
            # Not a shape we recognise: nothing to wake a subscriber with.
            return

        self.publish(event)


@asynccontextmanager
async def open_broker(listener_dsn: str) -> AsyncIterator[JobEventBroker]:
    """Run a broker attached to a dedicated listener connection (ADR 0010).

    Takes its own connection rather than borrowing from the pool: a LISTEN is
    session state, and a pooled connection would lose it on release.
    """
    broker = JobEventBroker()
    connection = await asyncpg.connect(listener_dsn)
    try:
        await connection.add_listener(CHANNEL, broker.handle_notification)
        try:
            yield broker
        finally:
            with contextlib.suppress(Exception):
                await connection.remove_listener(CHANNEL, broker.handle_notification)
    finally:
        await connection.close()
