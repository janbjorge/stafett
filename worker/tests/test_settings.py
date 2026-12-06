from datetime import timedelta

import httpx2
import pytest
from pydantic import ValidationError

from stafett_worker.main import build_deliverer
from stafett_worker.settings import SetupSettings, WorkerSettings

BAD_URL = "postgres://user:hunter2-marker@db:notaport/app"


@pytest.mark.parametrize("settings_cls", [WorkerSettings, SetupSettings])
def test_bad_database_url_error_hides_password(
    monkeypatch: pytest.MonkeyPatch,
    settings_cls: type[WorkerSettings] | type[SetupSettings],
) -> None:
    monkeypatch.setenv("DATABASE_URL", BAD_URL)
    with pytest.raises(ValidationError) as excinfo:
        settings_cls()  # type: ignore[call-arg]
    assert "hunter2-marker" not in str(excinfo.value)
    assert "hunter2-marker" not in repr(excinfo.value)


async def test_default_retry_budget_outlasts_a_receiver_deploy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://u@db/app")
    async with httpx2.AsyncClient() as client:
        policy = build_deliverer(WorkerSettings(), client).policy  # type: ignore[call-arg]
    waits = [policy.delay_for(n) for n in range(1, policy.max_attempts)]
    assert sum(waits, timedelta()) >= timedelta(minutes=30)
