"""Live job-change feed for the control plane.

The API and the delivery worker run as separate processes, so an in-process
event bus would never observe worker-side status transitions. Postgres is the
only place that sees every writer, so the change feed originates from a trigger
there (see ``migrations/0003_dashboard.sql``) and arrives over LISTEN/NOTIFY.

One listener connection serves every connected dashboard: the broker fans a
notification out to per-subscriber queues. The connection must be direct and
non-pooled — pgbouncer transaction pooling silently breaks listeners — which is
what ``Settings.listener_dsn`` is for.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

import asyncpg
import orjson

from stafett.domain.jobs.models import TenantId

CHANNEL = "stafett_jobs"

# Bounded so a browser that stops reading cannot grow a queue without limit.
# Overflow is safe to drop: subscribers use these as a hint to refresh, so
# coalescing bursts into one wake-up is the desired behaviour under load.
SUBSCRIBER_BACKLOG = 16


@dataclass(frozen=True, slots=True)
class JobChanged:
    tenant_id: TenantId
    status: str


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
        if not isinstance(payload, str):
            return
        try:
            decoded = orjson.loads(payload)
        except orjson.JSONDecodeError:
            return
        if not isinstance(decoded, dict):
            return

        tenant = decoded.get("tenant_id")
        status = decoded.get("status")
        if not isinstance(tenant, str) or not isinstance(status, str):
            return

        self.publish(JobChanged(tenant_id=TenantId(tenant), status=status))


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
                await connection.remove_listener(
                    CHANNEL, broker.handle_notification
                )
    finally:
        await connection.close()
