"""The HTTP API against a real ``stafett`` schema (ADR 0004).

``202`` means committed, so these tests count rows from a second
connection, never through the API that wrote them.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import asyncpg
import httpx2
import orjson
import pytest
import pytest_asyncio

from stafett_worker.api import (
    MAX_DEDUPE_KEY_LENGTH,
    MAX_HEADER_COUNT,
    MAX_HEADER_VALUE_LENGTH,
    MAX_PAYLOAD_BYTES,
    MAX_URL_LENGTH,
    create_api,
)
from stafett_worker.jobs import DELIVERY_ENTRYPOINT, JobStore

URL = "https://hooks.example.com/orders"


@pytest_asyncio.fixture
async def api(store: JobStore) -> AsyncIterator[httpx2.AsyncClient]:
    app = create_api()
    app.state.store = store
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://worker"
    ) as client:
        yield client


async def committed_rows(dsn: str) -> list[asyncpg.Record]:
    connection = await asyncpg.connect(dsn)
    try:
        return await connection.fetch(
            """
            SELECT id, entrypoint, payload, execute_after - now() AS wait
            FROM stafett.pgqueuer
            """
        )
    finally:
        await connection.close()


async def test_accepted_means_one_committed_row(
    api: httpx2.AsyncClient, dsn: str
) -> None:
    response = await api.post(
        "/enqueue",
        content=b'{"order": 42}',
        headers={
            "content-type": "application/json",
            "stafett-url": URL,
            "stafett-header-x-shop": "eu",
        },
    )

    assert response.status_code == 202
    body = response.json()
    [row] = await committed_rows(dsn)
    assert body == {
        "id": row["id"],
        "status": "queued",
        "status_url": f"/jobs/{row['id']}",
    }
    assert row["entrypoint"] == DELIVERY_ENTRYPOINT
    envelope = orjson.loads(row["payload"])
    assert envelope["v"] == 3
    assert envelope["url"] == URL
    assert envelope["payload"] == '{"order": 42}'
    assert envelope["headers"] == {"content-type": "application/json", "x-shop": "eu"}


async def test_the_caller_owns_its_headers(api: httpx2.AsyncClient, dsn: str) -> None:
    headers = {
        "user-agent": "shop/2",
        "webhook-signature": "v1,presigned",
        "x-forwarded-for": "10.1.2.3",
        "stafett-note": "mine",
        "content-type": "text/plain",
    }
    response = await api.post(
        "/enqueue",
        headers={
            "stafett-url": URL,
            **{f"stafett-header-{name}": value for name, value in headers.items()},
        },
    )

    assert response.status_code == 202
    [row] = await committed_rows(dsn)
    assert orjson.loads(row["payload"])["headers"] == headers


async def test_only_stafett_headers_are_forwarded(
    api: httpx2.AsyncClient, dsn: str
) -> None:
    response = await api.post(
        "/enqueue", headers={"stafett-url": URL, "x-shop": "eu", "accept": "*/*"}
    )

    assert response.status_code == 202
    [row] = await committed_rows(dsn)
    assert orjson.loads(row["payload"])["headers"] == {}


async def test_the_body_is_stored_byte_for_byte(
    api: httpx2.AsyncClient, dsn: str
) -> None:
    # Spacing, a float's digits, and an escape a JSON encoder would rewrite.
    body = '{"price":1.10,  "note":"caf\u00e9 \\u00e9"}'.encode()
    response = await api.post("/enqueue", content=body, headers={"stafett-url": URL})

    assert response.status_code == 202
    [row] = await committed_rows(dsn)
    assert orjson.loads(row["payload"])["payload"].encode() == body


async def test_a_failed_commit_answers_503_and_leaves_nothing(
    api: httpx2.AsyncClient, dsn: str
) -> None:
    # Fails at COMMIT, after the insert succeeded: the API must not answer
    # 202 for a row that never became visible.
    connection = await asyncpg.connect(dsn)
    try:
        await connection.execute(
            """
            CREATE FUNCTION public.fail_commit() RETURNS trigger
            LANGUAGE plpgsql AS $$
            BEGIN
                RAISE EXCEPTION 'forced commit failure';
            END
            $$;
            CREATE CONSTRAINT TRIGGER fail_commit
            AFTER INSERT ON stafett.pgqueuer
            DEFERRABLE INITIALLY DEFERRED
            FOR EACH ROW EXECUTE FUNCTION public.fail_commit();
            """
        )
    finally:
        await connection.close()

    response = await api.post("/enqueue", headers={"stafett-url": URL})

    assert response.status_code == 503
    assert await committed_rows(dsn) == []


async def test_a_live_dedupe_key_answers_409(api: httpx2.AsyncClient, dsn: str) -> None:
    headers = {"stafett-url": URL, "stafett-dedupe-key": "order-42"}
    first = await api.post("/enqueue", headers=headers)
    second = await api.post("/enqueue", headers=headers)

    assert first.status_code == 202
    assert second.status_code == 409
    assert len(await committed_rows(dsn)) == 1


async def test_delay_sets_the_first_attempt(api: httpx2.AsyncClient, dsn: str) -> None:
    response = await api.post(
        "/enqueue", headers={"stafett-url": URL, "stafett-delay-seconds": "3600"}
    )

    assert response.status_code == 202
    [row] = await committed_rows(dsn)
    assert 3590 < row["wait"].total_seconds() <= 3600


def h(name: str, value: str) -> tuple[bytes, bytes]:
    # Raw bytes, so the client sends what a careless caller would.
    return name.encode(), value.encode()


ROUTED = h("stafett-url", URL)


@pytest.mark.parametrize(
    ("headers", "body"),
    [
        pytest.param([], b"", id="url-missing"),
        pytest.param([h("stafett-url", "ftp://hooks.example.com/")], b"", id="scheme"),
        pytest.param(
            [h("stafett-url", "https://example.com/" + "a" * MAX_URL_LENGTH)],
            b"",
            id="url-length",
        ),
        pytest.param([ROUTED], b"a" * (MAX_PAYLOAD_BYTES + 1), id="payload-size"),
        pytest.param([ROUTED], b"caf\xe9", id="payload-not-utf8"),
        pytest.param(
            [
                ROUTED,
                *(
                    h(f"stafett-header-x-h{n}", "v")
                    for n in range(MAX_HEADER_COUNT + 1)
                ),
            ],
            b"",
            id="header-count",
        ),
        pytest.param(
            [ROUTED, h("stafett-header-x-h", "v" * (MAX_HEADER_VALUE_LENGTH + 1))],
            b"",
            id="header-value",
        ),
        pytest.param(
            [ROUTED, h("stafett-header-content-length", "1")], b"", id="framing"
        ),
        pytest.param([ROUTED, h("stafett-header-", "x")], b"", id="header-name"),
        pytest.param(
            [ROUTED, (b"stafett-header-x-h", "café".encode("latin-1"))],
            b"",
            id="header-ascii",
        ),
        pytest.param(
            [
                ROUTED,
                h("stafett-header-x-shop", "eu"),
                h("Stafett-Header-X-Shop", "us"),
            ],
            b"",
            id="header-repeated",
        ),
        pytest.param(
            [
                ROUTED,
                h("content-type", "text/plain"),
                h("stafett-header-content-type", "text/csv"),
            ],
            b"",
            id="content-type-twice",
        ),
        pytest.param(
            [ROUTED, h("stafett-dedupe-key", "k" * (MAX_DEDUPE_KEY_LENGTH + 1))],
            b"",
            id="dedupe-key",
        ),
        pytest.param([ROUTED, h("stafett-delay-seconds", "-1")], b"", id="delay"),
        pytest.param([ROUTED, h("stafett-priority", "1")], b"", id="unknown-option"),
        pytest.param([ROUTED, ROUTED], b"", id="option-repeated"),
    ],
)
async def test_each_limit_answers_422_and_writes_nothing(
    api: httpx2.AsyncClient,
    dsn: str,
    headers: list[tuple[bytes, bytes]],
    body: bytes,
) -> None:
    response = await api.post("/enqueue", content=body, headers=headers)

    assert response.status_code == 422
    assert await committed_rows(dsn) == []


async def test_a_new_job_reads_back_as_queued(api: httpx2.AsyncClient) -> None:
    enqueued = (await api.post("/enqueue", headers={"stafett-url": URL})).json()

    response = await api.get(enqueued["status_url"])

    assert response.status_code == 200
    status = response.json()
    assert (status["id"], status["status"], status["attempts"]) == (
        enqueued["id"],
        "queued",
        0,
    )


async def test_cancel_turns_a_queued_job_canceled(
    api: httpx2.AsyncClient, dsn: str
) -> None:
    enqueued = (await api.post("/enqueue", headers={"stafett-url": URL})).json()

    cancel = await api.delete(enqueued["status_url"])

    assert cancel.status_code == 204
    assert await committed_rows(dsn) == []
    status = (await api.get(enqueued["status_url"])).json()
    assert status["status"] == "canceled"


@pytest.mark.parametrize("method", ["GET", "DELETE"])
async def test_an_unknown_job_is_404(api: httpx2.AsyncClient, method: str) -> None:
    response = await api.request(method, "/jobs/987654321")
    assert response.status_code == 404


@pytest.mark.parametrize(
    ("engine_status", "shown"),
    [("picked", "delivering"), ("failed", "dead")],
)
async def test_cancel_leaves_a_started_job_alone(
    api: httpx2.AsyncClient, dsn: str, engine_status: str, shown: str
) -> None:
    # Delivery started or the job is in the DLQ: cancel must not touch it,
    # or a dead job would lose its replay.
    enqueued = (await api.post("/enqueue", headers={"stafett-url": URL})).json()
    connection = await asyncpg.connect(dsn)
    try:
        await connection.execute(
            """
            UPDATE stafett.pgqueuer SET status = $1::stafett.pgqueuer_status
            WHERE id = $2
            """,
            engine_status,
            enqueued["id"],
        )
    finally:
        await connection.close()

    cancel = await api.delete(enqueued["status_url"])

    assert cancel.status_code == 204
    assert len(await committed_rows(dsn)) == 1
    status = (await api.get(enqueued["status_url"])).json()
    assert status["status"] == shown
