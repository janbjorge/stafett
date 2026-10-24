"""End to end: ``POST /enqueue``, the real worker, a real receiver (E2).

Both roles start through ``create_app``, the same composition root the
container runs, against a schema from ``pgq upgrade``. The receiver is a
real HTTP server on loopback and checks every signature it is sent.
"""

from __future__ import annotations

import asyncio
import socket
import time
from collections.abc import AsyncIterator, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field
from datetime import timedelta

import asyncpg
import httpx2
import orjson
import pytest
import pytest_asyncio
import uvicorn
from pgqueuer.domain.types import JobId as EngineJobId
from standardwebhooks.webhooks import Webhook
from starlette.types import Receive, Scope, Send

from stafett_worker.jobs import DELIVERY_ENTRYPOINT, engine_queries
from stafett_worker.licensing import InvalidLicenseError
from stafett_worker.main import create_app
from stafett_worker.schema import SetupRequiredError
from stafett_worker.settings import WorkerSettings
from tests.conftest import Issuer

SECRET = "whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw"
MAX_ATTEMPTS = 2
SETTLE_SECONDS = 30.0
PICKUP_SECONDS = 5.0
FLUSH_INTERVAL = timedelta(seconds=0.1)
REPORT_INTERVAL_SECONDS = 0.2
# Nothing listens on the discard port: a report fails and only logs.
NO_PORTAL = "http://127.0.0.1:9/v1/usage"
# Signs keys for every process this module starts.
ISSUER = Issuer()


@dataclass(slots=True)
class Delivery:
    msg_id: str
    body: object


@dataclass(slots=True)
class Receiver:
    """Answers each POST with the next status, after verifying its signature."""

    statuses: list[int] = field(default_factory=list)
    deliveries: list[Delivery] = field(default_factory=list)
    webhook: Webhook = field(default_factory=lambda: Webhook(SECRET))
    # Set, each request waits for it before answering, so a test can count
    # how many deliveries are in flight at once.
    hold: asyncio.Event | None = None
    in_flight: int = 0

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return
        body = b""
        while True:
            message = await receive()
            body += message.get("body", b"")
            if not message.get("more_body"):
                break
        headers = {name.decode(): value.decode() for name, value in scope["headers"]}
        self.webhook.verify(body.decode(), headers)
        self.deliveries.append(Delivery(headers["webhook-id"], orjson.loads(body)))
        if self.hold is not None:
            self.in_flight += 1
            await self.hold.wait()
            self.in_flight -= 1
        status = self.statuses.pop(0) if self.statuses else 204
        await send({"type": "http.response.start", "status": status, "headers": []})
        await send({"type": "http.response.body", "body": b""})


@dataclass(slots=True)
class Portal:
    """A fake stafett.dev usage endpoint. Set, ``hang`` never answers."""

    reports: list[dict[str, object]] = field(default_factory=list)
    hang: bool = False

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return
        body = b""
        while True:
            message = await receive()
            body += message.get("body", b"")
            if not message.get("more_body"):
                break
        self.reports.append(orjson.loads(body))
        if self.hang:
            await asyncio.Event().wait()
        await send({"type": "http.response.start", "status": 202, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    def attempts(self) -> int:
        total = 0
        for report in self.reports:
            buckets = report["buckets"]
            assert isinstance(buckets, list)
            total += sum(bucket["attempts"] for bucket in buckets)
        return total


@asynccontextmanager
async def serving(app: Receiver | Portal, path: str) -> AsyncIterator[str]:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    server = uvicorn.Server(
        uvicorn.Config(
            app, log_level="warning", lifespan="off", timeout_graceful_shutdown=1
        )
    )
    task = asyncio.create_task(server.serve(sockets=[sock]))
    while not server.started:
        await asyncio.sleep(0.01)
    try:
        yield f"http://127.0.0.1:{port}{path}"
    finally:
        server.should_exit = True
        await task
        sock.close()


@pytest_asyncio.fixture
async def receiver() -> AsyncIterator[tuple[Receiver, str]]:
    app = Receiver()
    async with serving(app, "/hook") as url:
        yield app, url


@pytest_asyncio.fixture
async def portal() -> AsyncIterator[tuple[Portal, str]]:
    app = Portal()
    async with serving(app, "/v1/usage") as url:
        yield app, url


def settings(
    role: str,
    dsn: str,
    license_key: str | None,
    *,
    retry_delay: float = 0.1,
    concurrency: int = 10,
    report_url: str = NO_PORTAL,
) -> WorkerSettings:
    values: dict[str, object] = {
        "STAFETT_ROLE": role,
        "DATABASE_URL": dsn,
        "STAFETT_SIGNING_SECRET": SECRET,
        "STAFETT_MAX_DELIVERY_ATTEMPTS": MAX_ATTEMPTS,
        "STAFETT_RETRY_INITIAL_DELAY_SECONDS": retry_delay,
        "STAFETT_RETRY_MAX_DELAY_SECONDS": retry_delay,
        "STAFETT_CONCURRENCY": concurrency,
        "STAFETT_REPORT_URL": report_url,
        "STAFETT_REPORT_INTERVAL_SECONDS": REPORT_INTERVAL_SECONDS,
    }
    if license_key is not None:
        values["STAFETT_LICENSE_KEY"] = license_key
    return WorkerSettings.model_validate(values)


@pytest_asyncio.fixture
async def api(dsn: str) -> AsyncIterator[httpx2.AsyncClient]:
    app = create_app(
        settings("api", dsn, ISSUER.issue()),
        trusted_keys=ISSUER.trusted,
        flush_interval=FLUSH_INTERVAL,
    )
    async with (
        app.router.lifespan_context(app),
        httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), base_url="http://worker"
        ) as client,
    ):
        yield client


@asynccontextmanager
async def running_worker(
    dsn: str,
    *,
    retry_delay: float = 0.1,
    concurrency: int = 10,
    report_url: str = NO_PORTAL,
) -> AsyncIterator[None]:
    app = create_app(
        settings(
            "worker",
            dsn,
            ISSUER.issue(),
            retry_delay=retry_delay,
            concurrency=concurrency,
            report_url=report_url,
        ),
        trusted_keys=ISSUER.trusted,
        flush_interval=FLUSH_INTERVAL,
    )
    async with app.router.lifespan_context(app):
        yield


@pytest_asyncio.fixture
async def worker(dsn: str) -> AsyncIterator[None]:
    async with running_worker(dsn):
        yield


async def settled(
    api: httpx2.AsyncClient, job_id: int, done: Callable[[dict[str, object]], bool]
) -> dict[str, object]:
    deadline = time.monotonic() + SETTLE_SECONDS
    while True:
        status: dict[str, object] = (await api.get(f"/jobs/{job_id}")).json()
        if done(status):
            return status
        assert time.monotonic() < deadline, status
        await asyncio.sleep(0.05)


async def reasons(dsn: str, job_id: int) -> list[str]:
    connection = await asyncpg.connect(dsn)
    try:
        rows = await connection.fetch(
            """
            SELECT traceback::TEXT AS traceback FROM stafett.pgqueuer_log
            WHERE job_id = $1 AND traceback IS NOT NULL
            ORDER BY id
            """,
            job_id,
        )
    finally:
        await connection.close()
    return [row["traceback"] for row in rows]


async def test_a_job_is_delivered_once_and_signed(
    api: httpx2.AsyncClient,
    worker: None,
    receiver: tuple[Receiver, str],
) -> None:
    hook, url = receiver
    enqueued = (
        await api.post("/enqueue", json={"url": url, "payload": {"order": 42}})
    ).json()

    status = await settled(api, enqueued["id"], lambda s: s["status"] == "delivered")

    assert status["attempts"] == 1
    [delivery] = hook.deliveries
    assert delivery.body == {"order": 42}


async def test_retry_dead_letter_and_replay(
    api: httpx2.AsyncClient,
    worker: None,
    receiver: tuple[Receiver, str],
    dsn: str,
) -> None:
    hook, url = receiver
    hook.statuses = [503] * MAX_ATTEMPTS
    enqueued = (await api.post("/enqueue", json={"url": url})).json()
    job_id = enqueued["id"]

    dead = await settled(api, job_id, lambda s: s["status"] == "dead")
    assert dead["attempts"] == MAX_ATTEMPTS
    assert all("HTTP 503" in reason for reason in await reasons(dsn, job_id))

    # Replay is pgqueuer's own requeue, as `pgq requeue` runs it (ADR 0004).
    connection = await asyncpg.connect(dsn)
    try:
        await engine_queries(connection).requeue_jobs([EngineJobId(job_id)])
    finally:
        await connection.close()

    delivered = await settled(api, job_id, lambda s: s["status"] == "delivered")
    # The replay got a fresh retry budget, but the history only climbs.
    assert delivered["attempts"] == MAX_ATTEMPTS + 1
    assert len(hook.deliveries) == MAX_ATTEMPTS + 1
    assert {d.msg_id for d in hook.deliveries} == {hook.deliveries[0].msg_id}


async def test_an_unknown_envelope_version_dies_without_a_request(
    api: httpx2.AsyncClient,
    worker: None,
    receiver: tuple[Receiver, str],
    dsn: str,
) -> None:
    hook, url = receiver
    newer = {"v": 2, "msg_id": "m", "url": url, "payload": None, "headers": {}}
    connection = await asyncpg.connect(dsn)
    try:
        [engine_id] = await engine_queries(connection).enqueue(
            DELIVERY_ENTRYPOINT, orjson.dumps(newer)
        )
    finally:
        await connection.close()

    dead = await settled(api, int(engine_id), lambda s: s["status"] == "dead")

    assert dead["attempts"] == 1
    assert hook.deliveries == []
    [reason] = await reasons(dsn, int(engine_id))
    assert "unknown envelope version" in reason


async def test_a_retry_waits_out_its_backoff(
    api: httpx2.AsyncClient, receiver: tuple[Receiver, str], dsn: str
) -> None:
    hook, url = receiver
    hook.statuses = [503]
    async with running_worker(dsn, retry_delay=60):
        enqueued = (await api.post("/enqueue", json={"url": url})).json()
        await settled(api, enqueued["id"], lambda s: s["status"] == "retrying")

    connection = await asyncpg.connect(dsn)
    try:
        wait = await connection.fetchval(
            """
            SELECT execute_after - now() FROM stafett.pgqueuer WHERE id = $1
            """,
            enqueued["id"],
        )
    finally:
        await connection.close()
    assert 50 < wait.total_seconds() <= 60
    assert len(hook.deliveries) == 1


async def until(
    condition: Callable[[], bool], *, within: float = SETTLE_SECONDS
) -> None:
    deadline = time.monotonic() + within
    while not condition():
        assert time.monotonic() < deadline
        await asyncio.sleep(0.05)


async def test_concurrency_caps_each_worker_not_the_install(
    api: httpx2.AsyncClient, receiver: tuple[Receiver, str], dsn: str
) -> None:
    hook, url = receiver
    hook.hold = asyncio.Event()
    for _ in range(6):
        await api.post("/enqueue", json={"url": url})

    async with AsyncExitStack() as stack:
        # Each worker's shutdown waits for its in-flight requests, so the hold
        # is released before it, pass or fail (the stack unwinds in reverse).
        await stack.enter_async_context(running_worker(dsn, concurrency=2))
        stack.callback(hook.hold.set)
        await until(lambda: hook.in_flight == 2, within=PICKUP_SECONDS)
        await asyncio.sleep(0.5)
        assert hook.in_flight == 2

        # A second replica adds its own capacity rather than sharing one cap.
        await stack.enter_async_context(running_worker(dsn, concurrency=2))
        stack.callback(hook.hold.set)
        # Well under pgqueuer's 30 s stale-job re-pick, which would let a
        # second worker in even under a cap shared by the whole install.
        await until(lambda: hook.in_flight == 4, within=PICKUP_SECONDS)
        hook.hold.set()
        await until(lambda: len(hook.deliveries) == 6)


@pytest.mark.parametrize("role", ["api", "worker"])
@pytest.mark.parametrize(
    "license_key", [None, Issuer().issue()], ids=["unset", "foreign"]
)
def test_no_role_starts_without_a_valid_key(
    dsn: str, role: str, license_key: str | None
) -> None:
    with pytest.raises(InvalidLicenseError, match="https://stafett.dev"):
        create_app(settings(role, dsn, license_key), trusted_keys=ISSUER.trusted)


@pytest.mark.parametrize("role", ["api", "worker"])
async def test_no_role_starts_before_setup(postgres_container: str, role: str) -> None:
    app = create_app(
        settings(role, postgres_container, ISSUER.issue()),
        trusted_keys=ISSUER.trusted,
    )
    with pytest.raises(SetupRequiredError, match="stafett-worker setup"):
        async with app.router.lifespan_context(app):
            pass


async def usage(dsn: str) -> asyncpg.Record:
    connection = await asyncpg.connect(dsn)
    try:
        row = await connection.fetchrow(
            """
            SELECT coalesce(sum(attempts), 0) AS attempts,
                   coalesce(sum(delivered), 0) AS delivered,
                   coalesce(sum(retried), 0) AS retried,
                   coalesce(sum(dead), 0) AS dead,
                   coalesce(sum(delivered_bytes), 0) AS delivered_bytes
            FROM stafett.usage
            """
        )
    finally:
        await connection.close()
    assert row is not None
    return row


async def test_usage_matches_the_attempts_and_reaches_the_portal(
    api: httpx2.AsyncClient,
    receiver: tuple[Receiver, str],
    portal: tuple[Portal, str],
    dsn: str,
) -> None:
    hook, url = receiver
    fake, report_url = portal
    hook.statuses = [503]
    async with running_worker(dsn, report_url=report_url):
        first = (await api.post("/enqueue", json={"url": url, "payload": 1})).json()
        second = (await api.post("/enqueue", json={"url": url, "payload": 2})).json()
        for job in (first, second):
            await settled(api, job["id"], lambda s: s["status"] == "delivered")

        await until(lambda: fake.attempts() >= 3)

    # One 503, then two deliveries: three attempts of one byte each.
    row = await usage(dsn)
    assert dict(row) == {
        "attempts": 3,
        "delivered": 2,
        "retried": 1,
        "dead": 0,
        "delivered_bytes": 3,
    }
    replicas = fake.reports[-1]["replicas"]
    assert isinstance(replicas, dict)
    assert replicas["api"] >= 1 and replicas["worker"] >= 1


async def test_a_hung_portal_never_holds_up_delivery(
    api: httpx2.AsyncClient,
    receiver: tuple[Receiver, str],
    portal: tuple[Portal, str],
    dsn: str,
) -> None:
    hook, url = receiver
    fake, report_url = portal
    fake.hang = True
    async with running_worker(dsn, report_url=report_url):
        await until(lambda: len(fake.reports) >= 1)
        enqueued = (await api.post("/enqueue", json={"url": url})).json()

        await settled(api, enqueued["id"], lambda s: s["status"] == "delivered")

    assert len(hook.deliveries) == 1
