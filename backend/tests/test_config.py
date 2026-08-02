from __future__ import annotations

from collections.abc import Iterator

import pytest
from pydantic import ValidationError

from stafett.config import Settings, get_settings


@pytest.fixture(autouse=True)
def _clear_settings_cache() -> Iterator[None]:
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_settings_require_database_url_and_signing_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("STAFETT_DATABASE_URL", raising=False)
    monkeypatch.delenv("STAFETT_SIGNING_SECRET", raising=False)
    with pytest.raises(ValidationError):
        Settings()  # type: ignore[call-arg]


def test_listener_dsn_falls_back_to_database_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "STAFETT_DATABASE_URL", "postgresql://u:p@localhost:5432/stafett"
    )
    monkeypatch.setenv("STAFETT_SIGNING_SECRET", "whsec_test")
    monkeypatch.delenv("STAFETT_LISTENER_DATABASE_URL", raising=False)

    settings = Settings()  # type: ignore[call-arg]
    assert settings.listener_dsn == "postgresql://u:p@localhost:5432/stafett"
    assert "whsec_test" not in repr(settings.signing_secret)


def test_listener_dsn_uses_explicit_override(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "STAFETT_DATABASE_URL", "postgresql://u:p@localhost:5432/stafett"
    )
    monkeypatch.setenv(
        "STAFETT_LISTENER_DATABASE_URL",
        "postgresql://u:p@localhost:5432/stafett_direct",
    )
    monkeypatch.setenv("STAFETT_SIGNING_SECRET", "whsec_test")

    settings = get_settings()
    assert settings.listener_dsn.endswith("/stafett_direct")
