"""A customer's own pgqueuer in ``public`` and ours in ``stafett`` never meet."""

from __future__ import annotations

import asyncio

import asyncpg
from asyncpg.pool import PoolConnectionProxy
from pgqueuer.adapters.drivers.asyncpg import AsyncpgDriver
from pgqueuer.adapters.persistence import qb
from pgqueuer.adapters.persistence.queries import Queries
from pgqueuer.domain.settings import DBSettings
from pgqueuer.domain.types import Channel

from tests.dataplane.conftest import CHANNEL, SCHEMA, pgq, pgqueuer_connection

CUSTOMER = DBSettings(db_schema="public", channel=Channel("ch_pgqueuer"))
OURS = DBSettings(db_schema=SCHEMA, channel=Channel(CHANNEL))


def queries_for(driver: AsyncpgDriver, settings: DBSettings) -> Queries:
    return Queries(
        driver,
        qbe=qb.QueryBuilderEnvironment(settings),
        qbq=qb.QueryQueueBuilder(settings),
        qbs=qb.QuerySchedulerBuilder(settings),
    )


async def test_installs_beside_a_customers_pgqueuer_in_public(empty_db: str) -> None:
    async with pgqueuer_connection(empty_db) as connection:
        driver = AsyncpgDriver(connection)
        await queries_for(driver, CUSTOMER).install()

        code, output = await pgq(empty_db, "upgrade")
        assert code == 0, output

        customer = queries_for(driver, CUSTOMER)
        ours = queries_for(driver, OURS)
        await customer.enqueue("customer.task", b"theirs")
        await ours.enqueue("stafett.deliver", b"ours")

        assert {s.entrypoint for s in await customer.queue_size()} == {"customer.task"}
        assert {s.entrypoint for s in await ours.queue_size()} == {"stafett.deliver"}


async def test_notifies_only_on_its_own_channel(empty_db: str) -> None:
    received: dict[str, int] = {"ch_pgqueuer": 0, CHANNEL: 0}
    arrived = asyncio.Event()

    def on_notify(
        _conn: asyncpg.Connection | PoolConnectionProxy,
        _pid: int,
        channel: str,
        _payload: object,
    ) -> None:
        received[channel] += 1
        arrived.set()

    async with (
        pgqueuer_connection(empty_db) as connection,
        pgqueuer_connection(empty_db) as listener,
    ):
        driver = AsyncpgDriver(connection)
        await queries_for(driver, CUSTOMER).install()
        code, output = await pgq(empty_db, "upgrade")
        assert code == 0, output
        for channel in received:
            await listener.add_listener(channel, on_notify)

        # One transaction's notifications reach a listener together, so after
        # the first arrives nothing else from that enqueue is still in flight.
        await queries_for(driver, OURS).enqueue("stafett.deliver", b"ours")
        await asyncio.wait_for(arrived.wait(), timeout=5)
        assert received == {"ch_pgqueuer": 0, CHANNEL: 1}

        arrived.clear()
        await queries_for(driver, CUSTOMER).enqueue("customer.task", b"theirs")
        await asyncio.wait_for(arrived.wait(), timeout=5)
        assert received == {"ch_pgqueuer": 1, CHANNEL: 1}
