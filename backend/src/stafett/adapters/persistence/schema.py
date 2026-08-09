"""Apply the Postgres schema on startup.

``backend/migrations/`` holds a single ``0001_schema.sql``: pgqueuer's own
schema, vendored verbatim from ``pgq sql install``, followed by Stafett's
tables. That generated half is not idempotent (bare ``CREATE TYPE`` and
``CREATE TABLE``), so a file is applied once and recorded rather than re-run on
every boot.

Pre-alpha: the file is edited in place and the local DB wiped, rather than
appending a numbered fix-up (see AGENTS.md). The glob and the ledger stay so
that a second file can land later without changing this runner.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

from stafett.adapters.persistence.connections import open_connection

MIGRATIONS = Path(__file__).parents[4] / "migrations"

# Every process that boots against a fresh database runs this, so the whole
# sequence is serialised: claiming per file would let a second process start
# 0002 against 0001's objects while those are still uncommitted and invisible.
INSTALL_LOCK_KEY = 5741135

LEDGER_DDL = """
CREATE TABLE IF NOT EXISTS stafett_schema_migrations (
    name TEXT PRIMARY KEY,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
)
"""


async def install_jobs_schema(database_url: str) -> None:
    async with open_connection(database_url) as connection:
        await connection.execute(LEDGER_DDL)
        async with connection.transaction():
            await connection.execute(
                """
                SELECT pg_advisory_xact_lock($1)
                """,
                INSTALL_LOCK_KEY,
            )
            for migration in sorted(MIGRATIONS.glob("*.sql")):
                applied = await connection.fetchval(
                    """
                    SELECT true
                    FROM stafett_schema_migrations
                    WHERE name = $1
                    """,
                    migration.name,
                )
                if applied:
                    continue
                await connection.execute(migration.read_text())
                await connection.execute(
                    """
                    INSERT INTO stafett_schema_migrations (name) VALUES ($1)
                    """,
                    migration.name,
                )


def main() -> None:
    asyncio.run(install_jobs_schema(os.environ["STAFETT_DATABASE_URL"]))


if __name__ == "__main__":
    main()
