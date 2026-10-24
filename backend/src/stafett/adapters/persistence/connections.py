"""Context-manager helpers for asyncpg resources (ADR 0007)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import asyncpg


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
    ) as pool:
        yield pool


@asynccontextmanager
async def open_connection(dsn: str) -> AsyncIterator[asyncpg.Connection]:
    """Wrap asyncpg's Connection so call sites can ``async with`` (ADR 0007)."""
    connection = await asyncpg.connect(dsn)
    try:
        yield connection
    finally:
        await connection.close()
