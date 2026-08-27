"""Job change-feed fan-out to SSE subscribers."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from typing import cast

import orjson
import pytest
from starlette.requests import Request

from stafett.adapters.events import (
    SUBSCRIBER_BACKLOG,
    JobChanged,
    JobEventBroker,
)
from stafett.adapters.web.deps import ControlPlane
from stafett.adapters.web.routes import job_event_stream
from stafett.app import build_services, create_control_app
from stafett.domain.jobs.models import DEFAULT_TENANT_ID, JobId, TenantId

TENANT = DEFAULT_TENANT_ID
JOB = JobId(uuid.UUID("8f14e45f-ceea-467a-9f0a-1c3b5d7e9f11"))


def _changed(tenant: TenantId = TENANT) -> JobChanged:
    return JobChanged(tenant_id=tenant, job_id=JOB)


def _payload(tenant: str = str(TENANT)) -> str:
    return orjson.dumps({"job_id": str(JOB), "tenant_id": tenant}).decode()


async def test_notification_reaches_every_subscriber() -> None:
    """One listener connection must serve all open dashboards."""
    broker = JobEventBroker()

    async with broker.subscribe() as first, broker.subscribe() as second:
        assert broker.subscriber_count == 2
        broker.handle_notification(None, 0, "stafett_jobs", _payload())

        assert (await first.get()).job_id == JOB
        assert (await second.get()).job_id == JOB


async def test_subscribers_are_released_on_exit() -> None:
    broker = JobEventBroker()
    async with broker.subscribe():
        assert broker.subscriber_count == 1
    assert broker.subscriber_count == 0


async def test_tenant_is_carried_through_so_streams_can_filter() -> None:
    broker = JobEventBroker()

    async with broker.subscribe() as queue:
        broker.handle_notification(None, 0, "stafett_jobs", _payload("other"))
        assert (await queue.get()).tenant_id == TenantId("other")


async def test_job_id_is_carried_through_so_a_single_job_can_be_followed() -> None:
    broker = JobEventBroker()

    async with broker.subscribe() as queue:
        broker.handle_notification(None, 0, "stafett_jobs", _payload())
        assert (await queue.get()).job_id == JOB


async def test_a_stalled_subscriber_cannot_grow_without_bound() -> None:
    """Overflow is dropped: the queue is a refresh hint, not a log."""
    broker = JobEventBroker()

    async with broker.subscribe() as queue:
        for _ in range(SUBSCRIBER_BACKLOG * 3):
            broker.publish(_changed())

        assert queue.qsize() == SUBSCRIBER_BACKLOG


async def test_publishing_with_no_subscribers_is_a_no_op() -> None:
    JobEventBroker().publish(_changed())


async def test_malformed_payloads_are_ignored() -> None:
    """A bad NOTIFY must never take the stream down."""
    broker = JobEventBroker()

    async with broker.subscribe() as queue:
        broker.handle_notification(None, 0, "stafett_jobs", "not json")
        broker.handle_notification(None, 0, "stafett_jobs", "[1,2,3]")
        broker.handle_notification(None, 0, "stafett_jobs", "{}")
        broker.handle_notification(None, 0, "stafett_jobs", '{"tenant_id": 5}')
        broker.handle_notification(None, 0, "stafett_jobs", None)
        broker.handle_notification(
            None,
            0,
            "stafett_jobs",
            '{"job_id": "not-a-uuid", "tenant_id": "default", "status": "dead"}',
        )

        await asyncio.sleep(0)
        assert queue.empty()

        broker.handle_notification(None, 0, "stafett_jobs", _payload())
        assert queue.qsize() == 1


# --------------------------------------------------------------- SSE stream


class _StubRequest:
    """Only ``is_disconnected`` and the session are consulted by the stream."""

    def __init__(self) -> None:
        self.disconnected = False
        # No tenant key, which is what a staff password session looks like: the
        # stream then reads the default tenant (ADR 0037). It lives in the scope
        # because that is where SessionMiddleware puts it, and where the session
        # helpers read it from.
        self.session: dict[str, str] = {}
        self.scope: dict[str, object] = {"session": self.session}

    async def is_disconnected(self) -> bool:
        return self.disconnected


def _stream(broker: JobEventBroker) -> AsyncIterator[dict[str, str]]:
    app = create_control_app(build_services(broker=broker))
    plane = app.state.control_plane
    assert isinstance(plane, ControlPlane)
    return job_event_stream(cast(Request, _StubRequest()), plane)


async def test_stream_opens_with_the_rendered_shell_regions() -> None:
    """Filter-independent regions ship as HTML, so no refetch round-trip."""
    stream = _stream(JobEventBroker())

    opening = [await anext(stream) for _ in range(3)]

    assert [message["event"] for message in opening] == [
        "metrics",
        "dlq-badge",
        "freshness",
    ]
    assert 'id="metrics"' in opening[0]["data"]
    # Multi-line data would be split across SSE frames and rejoined with "\n",
    # so the pushed markup has to be collapsed to one line.
    assert all("\n" not in message["data"] for message in opening)
    # The freshness label carries its own timestamp so the browser can keep
    # counting between pushes instead of freezing at "just now".
    assert "data-since=" in opening[2]["data"]


async def test_stream_signals_filter_dependent_tables_after_a_change() -> None:
    broker = JobEventBroker()
    stream = _stream(broker)
    for _ in range(3):
        await anext(stream)

    broker.publish(_changed())
    following = [await anext(stream) for _ in range(4)]

    assert [message["event"] for message in following] == [
        "metrics",
        "dlq-badge",
        "freshness",
        "jobs-changed",
    ]


async def test_stream_ignores_changes_belonging_to_another_tenant() -> None:
    broker = JobEventBroker()
    stream = _stream(broker)
    for _ in range(3):
        await anext(stream)

    broker.publish(_changed(TenantId("elsewhere")))
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(anext(stream), timeout=0.5)


async def test_stream_coalesces_a_burst_into_one_push() -> None:
    """A hundred deliveries must cost one re-render, not a hundred."""
    broker = JobEventBroker()
    stream = _stream(broker)
    for _ in range(3):
        await anext(stream)

    for _ in range(10):
        broker.publish(_changed())

    pushed = [await anext(stream) for _ in range(4)]
    assert [message["event"] for message in pushed].count("jobs-changed") == 1

    # Nothing further is queued: the burst was drained, not replayed.
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(anext(stream), timeout=0.5)


async def test_stream_stops_when_the_client_goes_away() -> None:
    broker = JobEventBroker()
    request = _StubRequest()
    app = create_control_app(build_services(broker=broker))
    plane = app.state.control_plane
    stream = job_event_stream(cast(Request, request), plane)

    for _ in range(3):
        await anext(stream)

    request.disconnected = True
    with pytest.raises(StopAsyncIteration):
        await anext(stream)

    # The subscriber's queue is released rather than leaked.
    assert broker.subscriber_count == 0
