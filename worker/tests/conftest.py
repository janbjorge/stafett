"""Fixtures: a throwaway Postgres 17 set up by ``stafett-worker setup``.

The schema comes from the same command the Helm hook runs: pgqueuer's own
upgrade, then Stafett's usage and heartbeat tables (ADR 0004).
"""

from __future__ import annotations

import asyncio
import os
import sys
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from urllib.parse import quote, urlparse, urlunparse

import asyncpg
import jwt
import pytest
import pytest_asyncio
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from testcontainers.core.container import DockerContainer
from testcontainers.core.wait_strategies import HealthcheckWaitStrategy

from stafett_worker.jobs import JobStore
from stafett_worker.licensing import AUDIENCE, ISSUER, KEY_PREFIX
from stafett_worker.schema import setup

PGQ = Path(sys.executable).parent / "pgq"


class StafettPostgresContainer(DockerContainer):
    """Postgres container with a TCP ``pg_isready`` healthcheck wait strategy."""

    def __init__(
        self,
        image: str = "postgres:17",
        port: int = 5432,
        username: str | None = None,
        password: str | None = None,
        dbname: str | None = None,
    ) -> None:
        super().__init__(image=image)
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


def dsn_for(base_url: str, database: str) -> str:
    return urlunparse(urlparse(base_url)._replace(path=f"/{database}"))


async def pgq(dsn: str, *args: str) -> tuple[int, str]:
    env = {
        **os.environ,
        "PGDSN": dsn,
        "PGQUEUER_SCHEMA": "stafett",
        "PGQUEUER_CHANNEL": "stafett_ch_pgqueuer",
    }
    process = await asyncio.create_subprocess_exec(
        PGQ,
        *args,
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    stdout, _ = await process.communicate()
    assert process.returncode is not None
    return process.returncode, stdout.decode()


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def postgres_container() -> AsyncIterator[str]:
    container = StafettPostgresContainer("postgres:17")
    container.tmpfs["/var/lib/pg/data"] = "rw,size=1g"
    container = container.with_command(
        ["postgres", "-c", "fsync=off", "-c", "synchronous_commit=off"]
    ).with_envs(PGDATA="/var/lib/pg/data")
    with container as running:
        yield running.get_connection_url()


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def template_db(postgres_container: str) -> str:
    """One database with the schema installed, cloned for every test."""
    name = f"template_{uuid.uuid4().hex}"
    admin = await asyncpg.connect(dsn_for(postgres_container, "postgres"))
    try:
        await admin.execute(f"CREATE DATABASE {name}")
    finally:
        await admin.close()
    dsn = dsn_for(postgres_container, name)
    await setup(dsn)
    return dsn


@pytest_asyncio.fixture
async def dsn(template_db: str) -> AsyncIterator[str]:
    template = urlparse(template_db).path.strip("/")
    name = f"test_{uuid.uuid4().hex}"
    admin = await asyncpg.connect(dsn_for(template_db, "postgres"))
    try:
        await admin.execute(f"CREATE DATABASE {name} TEMPLATE {template}")
        yield dsn_for(template_db, name)
    finally:
        await admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        await admin.close()


@pytest_asyncio.fixture
async def empty_dsn(postgres_container: str) -> AsyncIterator[str]:
    name = f"empty_{uuid.uuid4().hex}"
    admin = await asyncpg.connect(dsn_for(postgres_container, "postgres"))
    try:
        await admin.execute(f"CREATE DATABASE {name}")
        yield dsn_for(postgres_container, name)
    finally:
        await admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        await admin.close()


@pytest_asyncio.fixture
async def pool(dsn: str) -> AsyncIterator[asyncpg.Pool]:
    async with asyncpg.create_pool(dsn, min_size=1, max_size=4) as created:
        yield created


@pytest_asyncio.fixture
async def store(pool: asyncpg.Pool) -> JobStore:
    return JobStore(pool)


class Issuer:
    """Plays the portal: signs license keys with a throwaway Ed25519 key."""

    kid = "test-kid"

    def __init__(self) -> None:
        self.private_key = Ed25519PrivateKey.generate()

    @property
    def trusted(self) -> dict[str, Ed25519PublicKey]:
        return {self.kid: self.private_key.public_key()}

    def claims(self) -> dict[str, object]:
        return {
            "iss": ISSUER,
            "aud": AUDIENCE,
            "sub": "customer-1",
            "jti": "license-1",
            "iat": 1_761_264_000,
        }

    def issue(self, claims: dict[str, object] | None = None) -> str:
        token = jwt.encode(
            self.claims() if claims is None else claims,
            self.private_key,
            algorithm="EdDSA",
            headers={"kid": self.kid},
        )
        return KEY_PREFIX + token


@pytest.fixture(scope="session")
def issuer() -> Issuer:
    return Issuer()
