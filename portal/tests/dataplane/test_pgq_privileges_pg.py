"""What the role running ``pgq upgrade`` needs on a customer's database.

Either ``CREATE`` on the database, or ownership of a schema ``stafett`` the
DBA created first. Nothing else: no superuser, no Stafett roles.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from urllib.parse import urlparse, urlunparse

import pytest_asyncio

from tests.dataplane.conftest import pgq, pgqueuer_connection


def as_role(dsn: str, role: str, password: str) -> str:
    parsed = urlparse(dsn)
    netloc = f"{role}:{password}@{parsed.hostname}:{parsed.port}"
    return urlunparse(parsed._replace(netloc=netloc))


@pytest_asyncio.fixture
async def role(empty_db: str) -> AsyncIterator[str]:
    # Roles are cluster-wide, so each test gets its own name.
    name = f"app_{uuid.uuid4().hex[:12]}"
    async with pgqueuer_connection(empty_db) as admin:
        await admin.execute(f"""CREATE ROLE {name} LOGIN PASSWORD '{name}'""")
        try:
            yield name
        finally:
            await admin.execute(f"""DROP OWNED BY {name} CASCADE""")
            await admin.execute(f"""DROP ROLE {name}""")


async def test_a_role_without_privileges_cannot_install(
    empty_db: str, role: str
) -> None:
    code, output = await pgq(as_role(empty_db, role, role), "upgrade")
    assert code != 0, output


async def test_create_on_the_database_is_enough(empty_db: str, role: str) -> None:
    database = urlparse(empty_db).path.strip("/")
    async with pgqueuer_connection(empty_db) as admin:
        await admin.execute(f"""GRANT CREATE ON DATABASE {database} TO {role}""")

    dsn = as_role(empty_db, role, role)
    code, output = await pgq(dsn, "upgrade")
    assert code == 0, output
    code, output = await pgq(dsn, "verify", "--expect", "present")
    assert code == 0, output


async def test_owning_a_precreated_schema_is_enough(empty_db: str, role: str) -> None:
    async with pgqueuer_connection(empty_db) as admin:
        await admin.execute(f"""CREATE SCHEMA stafett AUTHORIZATION {role}""")
        assert not await admin.fetchval(
            """
            SELECT has_database_privilege($1, current_database(), 'CREATE')
            """,
            role,
        )

    dsn = as_role(empty_db, role, role)
    code, output = await pgq(dsn, "upgrade")
    assert code == 0, output
    code, output = await pgq(dsn, "verify", "--expect", "present")
    assert code == 0, output
