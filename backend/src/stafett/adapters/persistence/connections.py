"""Context-manager helpers for asyncpg resources (ADR 0007)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import asyncpg
import orjson


async def install_orjson_codecs(connection: asyncpg.Connection) -> None:
    """Route JSON / JSONB through orjson (ADR 0007)."""

    def encode(value: object) -> str:
        return orjson.dumps(value).decode()

    await connection.set_type_codec(
        "jsonb",
        encoder=encode,
        decoder=orjson.loads,
        schema="pg_catalog",
    )
    await connection.set_type_codec(
        "json",
        encoder=encode,
        decoder=orjson.loads,
        schema="pg_catalog",
    )


@asynccontextmanager
async def open_pool(
    dsn: str,
    *,
    min_size: int = 1,
    max_size: int = 10,
) -> AsyncIterator[asyncpg.Pool]:
    async with asyncpg.create_pool(
        dsn,
        min_size=min_size,
        max_size=max_size,
        init=install_orjson_codecs,
    ) as pool:
        yield pool


@asynccontextmanager
async def open_connection(dsn: str) -> AsyncIterator[asyncpg.Connection]:
    """Wrap asyncpg's Connection so call sites can ``async with`` (ADR 0007)."""
    connection = await asyncpg.connect(dsn)
    try:
        await install_orjson_codecs(connection)
        yield connection
    finally:
        await connection.close()
