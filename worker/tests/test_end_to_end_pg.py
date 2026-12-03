"""End to end: ``POST /enqueue``, the real worker, a real receiver (E2).

Both roles start through the composition root the container runs, against a
schema from ``pgq upgrade``. The receiver is a real HTTP server on loopback and
checks every signature it is sent.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import socket
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field
from datetime import timedelta

import asyncpg
import httpx2
import pytest
import pytest_asyncio
import uvicorn
from pgqueuer.domain.types import JobId as EngineJobId
from standardwebhooks.webhooks import Webhook
from starlette.types import Receive, Scope, Send

from stafett_worker.jobs import DELIVERY_ENTRYPOINT, engine_queries
from stafett_worker.main import create_enqueue_app, run_deliver
from stafett_worker.schema import SetupRequiredError
from stafett_worker.settings import WorkerSettings

SECRET = "whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw"
MAX_ATTEMPTS = 2
SETTLE_SECONDS = 30.0
PICKUP_SECONDS = 5.0


@dataclass(slots=True)
class Delivery:
    msg_id: str
    body: object
    raw: bytes = b""
    headers: dict[str, str] = field(default_factory=dict)


@dataclass(slots=True)
class Receiver:
    """Answers each POST with the next status, after verifying its signature.

    With ``webhook`` unset it takes unsigned deliveries as they come.
    """

    statuses: list[int] = field(default_factory=list)
    deliveries: list[Delivery] = field(default_factory=list)
    webhook: Webhook | None = field(default_factory=lambda: Webhook(SECRET))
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
        if self.webhook is None:
            self.deliveries.append(Delivery("", None, body, headers))
        else:
            self.webhook.verify(body.decode(), headers)
            self.deliveries.append(
                Delivery(headers["webhook-id"], json.loads(body), body, headers)
            )
        if self.hold is not None:
            self.in_flight += 1
            await self.hold.wait()
            self.in_flight -= 1
        status = self.statuses.pop(0) if self.statuses else 204
        await send({"type": "http.response.start", "status": status, "headers": []})
        await send({"type": "http.response.body", "body": b""})


@asynccontextmanager
async def serving(app: Receiver, path: str) -> AsyncIterator[str]:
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


def settings(
    dsn: str,
    *,
    concurrency: int = 10,
    signed: bool = True,
) -> WorkerSettings:
    values: dict[str, object] = {
        "DATABASE_URL": dsn,
        "STAFETT_MAX_DELIVERY_ATTEMPTS": MAX_ATTEMPTS,
        "STAFETT_CONCURRENCY": concurrency,
    }
    if signed:
        values["STAFETT_SIGNING_SECRET"] = SECRET
    return WorkerSettings.model_validate(values)


@pytest_asyncio.fixture
async def api(dsn: str) -> AsyncIterator[httpx2.AsyncClient]:
    app = create_enqueue_app(settings(dsn))
    async with (
        app.router.lifespan_context(app),
        httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), base_url="http://worker"
        ) as client,
    ):
        yield client


@asynccontextmanager
async def running_worker(
    dsn: str, *, concurrency: int = 10, signed: bool = True
) -> AsyncIterator[None]:
    task = asyncio.create_task(
        run_deliver(settings(dsn, concurrency=concurrency, signed=signed))
    )
    try:
        yield
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


@pytest.fixture(autouse=True)
def short_retry_ceiling(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("stafett_worker.main.RETRY_MAX_DELAY", timedelta(seconds=0.1))


@pytest_asyncio.fixture
async def worker(dsn: str) -> AsyncIterator[None]:
    async with running_worker(dsn):
        yield


async def state(dsn: str, job_id: int) -> str | None:
    """The queue row's status, else the newest log status once the row is gone."""
    connection = await asyncpg.connect(dsn)
    try:
        value: str | None = await connection.fetchval(
            """
            SELECT COALESCE(
                (SELECT status::TEXT FROM stafett.pgqueuer WHERE id = $1),
                (
                    SELECT status::TEXT FROM stafett.pgqueuer_log
                    WHERE job_id = $1 ORDER BY created DESC, id DESC LIMIT 1
                )
            )
            """,
            job_id,
        )
        return value
    finally:
        await connection.close()


async def eventually(check: Callable[[], Awaitable[bool]]) -> None:
    deadline = time.monotonic() + SETTLE_SECONDS
    while not await check():
        assert time.monotonic() < deadline
        await asyncio.sleep(0.05)


async def settled(dsn: str, job_id: int, status: str) -> None:
    async def check() -> bool:
        return await state(dsn, job_id) == status

    await eventually(check)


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


async def reasons_found(dsn: str, job_id: int) -> bool:
    return bool(await reasons(dsn, job_id))


async def enqueue(
    api: httpx2.AsyncClient, url: str, payload: bytes = b"{}"
) -> httpx2.Response:
    # The signed receiver verifies with Standard Webhooks, which parses JSON.
    return await api.post(
        "/enqueue",
        content=payload,
        headers={"content-type": "application/json", "stafett-url": url},
    )


async def test_a_job_is_delivered_once_and_signed(
    api: httpx2.AsyncClient,
    worker: None,
    receiver: tuple[Receiver, str],
    dsn: str,
) -> None:
    hook, url = receiver
    enqueued = (await enqueue(api, url, b'{"order": 42}')).json()

    await settled(dsn, enqueued["id"], "successful")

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
    enqueued = (await enqueue(api, url)).json()
    job_id = enqueued["id"]

    await settled(dsn, job_id, "failed")
    assert len(hook.deliveries) == MAX_ATTEMPTS
    assert all("HTTP 503" in reason for reason in await reasons(dsn, job_id))

    # Replay is pgqueuer's own requeue, as `pgq requeue` runs it (ADR 0004).
    connection = await asyncpg.connect(dsn)
    try:
        await engine_queries(connection).requeue_jobs([EngineJobId(job_id)])
    finally:
        await connection.close()

    await settled(dsn, job_id, "successful")
    # The replay got a fresh retry budget, but the history only climbs.
    assert len(hook.deliveries) == MAX_ATTEMPTS + 1
    assert {d.msg_id for d in hook.deliveries} == {hook.deliveries[0].msg_id}


async def test_an_unknown_envelope_version_dies_without_a_request(
    api: httpx2.AsyncClient,
    worker: None,
    receiver: tuple[Receiver, str],
    dsn: str,
) -> None:
    hook, url = receiver
    newer = {"v": 4, "msg_id": "m", "url": url, "payload": "", "headers": {}}
    connection = await asyncpg.connect(dsn)
    try:
        [engine_id] = await engine_queries(connection).enqueue(
            DELIVERY_ENTRYPOINT, json.dumps(newer).encode()
        )
    finally:
        await connection.close()

    await settled(dsn, int(engine_id), "failed")

    assert hook.deliveries == []
    [reason] = await reasons(dsn, int(engine_id))
    assert "unknown envelope version" in reason


async def test_a_retry_waits_out_its_backoff(
    api: httpx2.AsyncClient,
    receiver: tuple[Receiver, str],
    dsn: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "stafett_worker.main.RETRY_INITIAL_DELAY", timedelta(seconds=60)
    )
    monkeypatch.setattr("stafett_worker.main.RETRY_MAX_DELAY", timedelta(seconds=60))
    hook, url = receiver
    hook.statuses = [503]
    async with running_worker(dsn):
        enqueued = (await enqueue(api, url)).json()
        await eventually(lambda: reasons_found(dsn, enqueued["id"]))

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
        await enqueue(api, url)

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


async def test_no_role_starts_before_setup(postgres_container: str) -> None:
    config = settings(postgres_container)
    app = create_enqueue_app(config)
    with pytest.raises(SetupRequiredError, match="with `setup`"):
        async with app.router.lifespan_context(app):
            pass
    with pytest.raises(SetupRequiredError, match="with `setup`"):
        await run_deliver(config)


async def test_an_unsigned_worker_sends_the_callers_body_and_headers(
    api: httpx2.AsyncClient, receiver: tuple[Receiver, str], dsn: str
) -> None:
    hook, url = receiver
    hook.webhook = None
    response = await api.post(
        "/enqueue",
        content=b"<order id='42'/>",
        headers={
            "Content-Type": "application/xml",
            "Stafett-Url": url,
            "Stafett-Header-User-Agent": "shop/2",
            "Stafett-Header-Webhook-Signature": "v1,presigned",
        },
    )
    assert response.status_code == 202

    async with running_worker(dsn, signed=False):
        await settled(dsn, response.json()["id"], "successful")

    [delivery] = hook.deliveries
    assert delivery.raw == b"<order id='42'/>"
    assert delivery.headers["content-type"] == "application/xml"
    assert delivery.headers["user-agent"] == "shop/2"
    assert delivery.headers["webhook-signature"] == "v1,presigned"
    assert "webhook-id" not in delivery.headers
