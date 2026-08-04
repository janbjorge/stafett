"""Postgres fixtures for integration tests (testcontainers, pgqueuer-style)."""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import quote, urlparse, urlunparse

import asyncpg
import pytest
import pytest_asyncio
from pgqueuer import AsyncpgPoolDriver, Queries
from testcontainers.core.container import DockerContainer
from testcontainers.core.wait_strategies import HealthcheckWaitStrategy

from stafett.adapters.persistence.schema import install_jobs_schema


class StafettPostgresContainer(DockerContainer):
    """Postgres container with a TCP ``pg_isready`` healthcheck wait strategy."""

    def __init__(
        self,
        image: str = "postgres:17",
        port: int = 5432,
        username: str | None = None,
        password: str | None = None,
        dbname: str | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(image=image, **kwargs)
        self.port = port
        self.username = username or "test"
        self.password = password or "test"
        self.dbname = dbname or "test"

        self.with_exposed_ports(port)
        self.with_env("POSTGRES_USER", self.username)
        self.with_env("POSTGRES_PASSWORD", self.password)
        self.with_env("POSTGRES_DB", self.dbname)
        # Image initdb logs "ready" before TCP accepts; docker's healthcheck
        # waits until pg_isready succeeds over 127.0.0.1.
        self._kwargs.setdefault(
            "healthcheck",
            {
                "test": [
                    "CMD",
                    "pg_isready",
                    "-h",
                    "127.0.0.1",
                    "-U",
                    self.username,
                ],
                "interval": 500_000_000,  # docker durations are nanoseconds
                "timeout": 2_000_000_000,
                "retries": 120,
            },
        )
        self.waiting_for(HealthcheckWaitStrategy())

    def get_connection_url(self, host: str | None = None) -> str:
        if self._container is None:
            raise RuntimeError("container has not been started")

        host = host or self.get_container_host_ip()
        port = self.get_exposed_port(self.port)
        quoted_password = quote(self.password, safe=" +")
        return (
            f"postgresql://{self.username}:{quoted_password}"
            f"@{host}:{port}/{self.dbname}"
        )


def build_dsn_for(base_url: str, path: str) -> str:
    return urlunparse(urlparse(base_url)._replace(path=path))


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def postgres_container() -> AsyncIterator[str]:
    """Session Postgres DSN backed by a throwaway testcontainer."""
    postgres_version = os.environ.get("POSTGRES_VERSION", "17")
    commands = [
        "postgres",
        "-c",
        "fsync=off",
        "-c",
        "full_page_writes=off",
        "-c",
        "jit=off",
        "-c",
        "synchronous_commit=off",
        "-c",
        "checkpoint_timeout=30min",
        "-c",
        "max_wal_size=512MB",
        "-c",
        "checkpoint_completion_target=0.9",
        "-c",
        "shared_buffers=128MB",
        "-c",
        "autovacuum_naptime=5s",
    ]
    if int(postgres_version) >= 16:
        commands.extend(["-c", "vacuum_buffer_usage_limit=8MB"])

    container = StafettPostgresContainer(f"postgres:{postgres_version}")
    # Assign on .tmpfs directly: constructor kwargs collide with create(tmpfs=...),
    # and with_tmpfs_mount stores a bare size that Docker rejects as an option.
    container.tmpfs["/var/lib/pg/data"] = "rw,size=1g"
    container = container.with_command(commands).with_envs(PGDATA="/var/lib/pg/data")

    with container as running:
        yield running.get_connection_url()


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def migrated_db(postgres_container: str) -> AsyncIterator[str]:
    """Template DB with pgqueuer + Stafett schemas installed once per session."""
    parent = f"parent_{uuid.uuid4().hex}"
    admin_dsn = build_dsn_for(postgres_container, "/postgres")
    parent_dsn = build_dsn_for(postgres_container, f"/{parent}")

    async with asyncpg.create_pool(dsn=admin_dsn) as pool:
        await pool.execute(f"CREATE DATABASE {parent}")

    async with asyncpg.create_pool(dsn=parent_dsn) as pool:
        await Queries(AsyncpgPoolDriver(pool)).install()
    await install_jobs_schema(parent_dsn)

    yield parent_dsn


@pytest_asyncio.fixture
async def dsn(migrated_db: str) -> AsyncIterator[str]:
    """Fresh DB per test, cloned from the migrated template."""
    parent = urlparse(migrated_db).path.strip("/")
    child = f"test_{uuid.uuid4().hex}"
    admin_dsn = build_dsn_for(migrated_db, "/postgres")

    async with asyncpg.create_pool(dsn=admin_dsn) as pool:
        await pool.execute(f"CREATE DATABASE {child} TEMPLATE {parent}")
        try:
            yield build_dsn_for(migrated_db, f"/{child}")
        finally:
            await pool.execute(f'DROP DATABASE IF EXISTS "{child}" WITH (FORCE)')


@pytest.fixture(autouse=True)
def resolve_callback_hosts_to_public_ip(monkeypatch: pytest.MonkeyPatch) -> None:
    """Avoid real DNS in tests that use fictional callback hosts.

    Literal private IPs and blocked hostnames are still rejected before resolve.
    Tests that need a private resolution pass an explicit ``resolve=`` or
    monkeypatch ``_resolve_ips`` themselves.
    """

    async def public_resolve(_host: str) -> list[str]:
        return ["93.184.216.34"]

    monkeypatch.setattr(
        "stafett.domain.jobs.callback_url._resolve_ips",
        public_resolve,
    )
