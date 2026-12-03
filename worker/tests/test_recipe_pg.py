"""The recipe in docs/reference.md enqueues a delivery in the app's transaction.

The test runs the documented code itself, so the docs cannot drift from the
engine settings and the envelope the worker reads.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable
from pathlib import Path
from typing import Protocol, cast

import asyncpg
import pytest
from standardwebhooks.webhooks import Webhook

from stafett_worker.envelope import DeliveryEnvelope
from stafett_worker.jobs import DELIVERY_ENTRYPOINT, ENGINE
from tests.test_end_to_end_pg import (
    SECRET,
    Receiver,
    receiver,
    running_worker,
    settled,
)

HEADING = "## Enqueue in your own transaction"
REFERENCE = Path(__file__).parents[2] / "docs" / "reference.md"


class EnqueueDelivery(Protocol):
    def __call__(
        self,
        connection: asyncpg.Connection,
        *,
        url: str,
        body: str,
        headers: dict[str, str] | None = None,
        dedupe_key: str | None = None,
    ) -> Awaitable[int]: ...


__all__ = ["receiver"]


class AppError(Exception):
    pass


def recipe() -> dict[str, object]:
    text = REFERENCE.read_text()
    assert HEADING in text.splitlines(), f"docs/reference.md has no '{HEADING}'"
    after = text.split(HEADING + "\n", 1)[1]
    assert "```python\n" in after, f"'{HEADING}' has no python block"
    code = after.split("```python\n", 1)[1].split("```", 1)[0]
    namespace: dict[str, object] = {}
    exec(code, namespace)  # noqa: S102
    return namespace


def enqueue_delivery() -> EnqueueDelivery:
    return cast(EnqueueDelivery, recipe()["enqueue_delivery"])


async def create_app_table(connection: asyncpg.Connection) -> None:
    await connection.execute("CREATE TABLE app_orders (id INT)")


async def queue_rows(connection: asyncpg.Connection) -> list[asyncpg.Record]:
    return await connection.fetch(
        """
        SELECT id, entrypoint, payload FROM stafett.pgqueuer ORDER BY id
        """
    )


def test_the_recipe_pins_the_engine_settings() -> None:
    assert recipe()["STAFETT"] == ENGINE


async def test_a_commit_keeps_the_app_row_and_the_job(dsn: str) -> None:
    connection = await asyncpg.connect(dsn)
    try:
        await create_app_table(connection)
        async with connection.transaction():
            await connection.execute("INSERT INTO app_orders VALUES (1)")
            job_id = await enqueue_delivery()(
                connection,
                url="https://hooks.example.com/orders",
                body='{"order": 1}',
                headers={"content-type": "application/json"},
            )
        [row] = await queue_rows(connection)
        assert await connection.fetchval("SELECT count(*) FROM app_orders") == 1
    finally:
        await connection.close()

    assert row["id"] == job_id
    assert row["entrypoint"] == DELIVERY_ENTRYPOINT
    envelope = DeliveryEnvelope.decode(row["payload"])
    assert envelope.payload == '{"order": 1}'
    assert envelope.headers == {"content-type": "application/json"}
    parsed = uuid.UUID(envelope.msg_id)
    assert parsed.version == 7


async def test_a_rollback_drops_the_app_row_and_the_job(dsn: str) -> None:
    connection = await asyncpg.connect(dsn)
    try:
        await create_app_table(connection)
        with pytest.raises(AppError):
            async with connection.transaction():
                await connection.execute("INSERT INTO app_orders VALUES (1)")
                await enqueue_delivery()(
                    connection, url="https://hooks.example.com/orders", body="{}"
                )
                raise AppError
        assert await queue_rows(connection) == []
        assert await connection.fetchval("SELECT count(*) FROM app_orders") == 0
    finally:
        await connection.close()


async def test_the_committed_job_is_delivered_signed(
    dsn: str, receiver: tuple[Receiver, str]
) -> None:
    hook, url = receiver
    connection = await asyncpg.connect(dsn)
    try:
        async with connection.transaction():
            job_id = await enqueue_delivery()(
                connection,
                url=url,
                body='{"order": 1}',
                headers={"content-type": "application/json", "x-shop": "eu"},
            )
        [row] = await queue_rows(connection)
    finally:
        await connection.close()

    async with running_worker(dsn):
        await settled(dsn, job_id, "successful")

    [delivery] = hook.deliveries
    assert delivery.raw == b'{"order": 1}'
    assert delivery.headers["x-shop"] == "eu"
    Webhook(SECRET).verify(delivery.raw.decode(), delivery.headers)
    assert delivery.msg_id == DeliveryEnvelope.decode(row["payload"]).msg_id
