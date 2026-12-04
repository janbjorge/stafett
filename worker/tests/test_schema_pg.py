"""``stafett-worker setup`` and the startup check that it has run (ADR 0004)."""

from __future__ import annotations

import asyncpg
import pytest

from stafett_worker.schema import SetupRequiredError, require_setup, setup
from tests.conftest import pgq


async def test_setup_installs_what_pgq_upgrade_would_and_reruns(
    empty_dsn: str,
) -> None:
    connection = await asyncpg.connect(empty_dsn)
    try:
        with pytest.raises(SetupRequiredError) as missing:
            await require_setup(connection)
        assert "stafett.pgqueuer" in missing.value.missing

        await setup(empty_dsn)
        await setup(empty_dsn)

        await require_setup(connection)
    finally:
        await connection.close()
    # pgqueuer's own planner sees nothing left to do.
    code, output = await pgq(empty_dsn, "upgrade", "--plan")
    assert code == 0, output
    assert "already up to date" in output


async def test_setup_applies_autovacuum_settings(empty_dsn: str) -> None:
    await setup(empty_dsn)
    connection = await asyncpg.connect(empty_dsn)
    try:
        options = await connection.fetchval(
            """
            SELECT reloptions FROM pg_class WHERE oid = 'stafett.pgqueuer'::regclass
            """
        )
    finally:
        await connection.close()
    assert "autovacuum_vacuum_scale_factor=0.01" in options
    assert "fillfactor=70" in options
