"""``pgq upgrade`` installs and upgrades schema ``stafett`` on its own."""

from __future__ import annotations

import asyncio

from tests.dataplane.conftest import pgq


async def test_upgrade_installs_on_an_empty_database(empty_db: str) -> None:
    code, output = await pgq(empty_db, "upgrade")
    assert code == 0, output
    code, output = await pgq(empty_db, "verify", "--expect", "present")
    assert code == 0, output


async def test_rerun_has_nothing_to_apply(stafett_db: str) -> None:
    code, output = await pgq(stafett_db, "upgrade", "--plan")
    assert code == 0, output
    assert "already up to date" in output


async def test_concurrent_upgrades_converge(empty_db: str) -> None:
    # Every replica's hook may start at once; pgqueuer's advisory lock
    # serialises them.
    runs = await asyncio.gather(*(pgq(empty_db, "upgrade") for _ in range(4)))
    assert [code for code, _ in runs] == [0, 0, 0, 0], runs
    code, output = await pgq(empty_db, "verify", "--expect", "present")
    assert code == 0, output
