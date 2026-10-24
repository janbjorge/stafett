"""``stafett-worker setup``: pgqueuer's schema, then Stafett's two tables.

The Helm hook Job and the compose one-shot run it before any pod starts, so
runtime pods need no DDL rights. pgqueuer's own upgrade owns its objects
(ADR 0004). Stafett's tables are idempotent ``IF NOT EXISTS`` statements,
never a migration runner: a later column is an ``ADD COLUMN IF NOT EXISTS``.
"""

from __future__ import annotations

import asyncpg

from stafett_worker.jobs import engine_queries

STAFETT_TABLES = """
CREATE TABLE IF NOT EXISTS stafett.usage (
    bucket_start TIMESTAMPTZ NOT NULL,
    attempts BIGINT NOT NULL DEFAULT 0,
    delivered BIGINT NOT NULL DEFAULT 0,
    retried BIGINT NOT NULL DEFAULT 0,
    dead BIGINT NOT NULL DEFAULT 0,
    delivered_bytes BIGINT NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    reported_at TIMESTAMPTZ,
    CONSTRAINT usage_pkey PRIMARY KEY (bucket_start)
);
CREATE TABLE IF NOT EXISTS stafett.workers (
    id TEXT NOT NULL,
    role TEXT NOT NULL,
    version TEXT NOT NULL,
    started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    seen_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT workers_pkey PRIMARY KEY (id),
    CONSTRAINT workers_role_check CHECK (role IN ('api', 'worker'))
);
"""

REQUIRED_TABLES = [
    "stafett.pgqueuer",
    "stafett.pgqueuer_log",
    "stafett.usage",
    "stafett.workers",
]
SETUP_HINT = "run `stafett-worker setup` against this database first"


class SetupRequiredError(Exception):
    def __init__(self, missing: list[str]) -> None:
        super().__init__(f"missing {', '.join(missing)}; {SETUP_HINT}")
        self.missing = missing


async def setup(dsn: str) -> None:
    # One connection: pgqueuer's schema lock is session-scoped.
    connection = await asyncpg.connect(dsn)
    try:
        await engine_queries(connection).apply_upgrade()
        await connection.execute(STAFETT_TABLES)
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
