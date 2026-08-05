"""Install Stafett-owned Postgres schema for local/deployment startup.

Pre-alpha: ``backend/migrations/`` holds a single ``0001_schema.sql`` that is
edited in place (see AGENTS.md). The glob stays so a later numbered log can
land without changing this runner.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

from stafett.adapters.persistence.connections import open_connection

MIGRATIONS = Path(__file__).parents[4] / "migrations"


async def install_jobs_schema(database_url: str) -> None:
    async with open_connection(database_url) as connection:
        for migration in sorted(MIGRATIONS.glob("*.sql")):
            await connection.execute(migration.read_text())


def main() -> None:
    asyncio.run(install_jobs_schema(os.environ["STAFETT_DATABASE_URL"]))


if __name__ == "__main__":
    main()
