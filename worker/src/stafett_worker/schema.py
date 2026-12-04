"""``stafett-worker setup``: pgqueuer's upgrade into schema ``stafett``.

The chart's and the manifest's init containers and the compose one-shot run
it before ``enqueue`` or ``deliver`` starts, with the same ``DATABASE_URL``,
so that role needs the DDL rights. pgqueuer's own upgrade owns every object
(ADR 0004); the schema and channel are set in code, never from the
environment, so a customer's own ``PGQUEUER_*`` settings cannot redirect it.
"""

from __future__ import annotations

import asyncpg

from stafett_worker.jobs import engine_queries

REQUIRED_TABLES = [
    "stafett.pgqueuer",
    "stafett.pgqueuer_log",
]
SETUP_HINT = "run either image with `setup` against this database first"


class SetupRequiredError(Exception):
    def __init__(self, missing: list[str]) -> None:
        super().__init__(f"missing {', '.join(missing)}; {SETUP_HINT}")
        self.missing = missing


async def setup(dsn: str) -> None:
    # One connection: pgqueuer's schema lock is session-scoped.
    connection = await asyncpg.connect(dsn)
    try:
        queries = engine_queries(connection)
        await queries.apply_upgrade()
        await queries.optimize_autovacuum()
    finally:
        await connection.close()


async def require_setup(connection: asyncpg.Connection | asyncpg.Pool) -> None:
    rows = await connection.fetch(
        """
        SELECT name FROM unnest($1::TEXT[]) AS name
        WHERE to_regclass(name) IS NULL
        ORDER BY name
        """,
        REQUIRED_TABLES,
    )
    if rows:
        raise SetupRequiredError([row["name"] for row in rows])
