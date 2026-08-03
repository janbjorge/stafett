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


def test_delivery_timeouts_default_and_override(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "STAFETT_DATABASE_URL", "postgresql://u:p@localhost:5432/stafett"
    )
    monkeypatch.setenv("STAFETT_SIGNING_SECRET", "whsec_test")
    monkeypatch.delenv("STAFETT_DELIVERY_TIMEOUT_SECONDS", raising=False)
    monkeypatch.delenv("STAFETT_DELIVERY_CONNECT_TIMEOUT_SECONDS", raising=False)

    defaults = Settings()  # type: ignore[call-arg]
    assert defaults.delivery_timeout_seconds == 30.0
    assert defaults.delivery_connect_timeout_seconds == 5.0

    monkeypatch.setenv("STAFETT_DELIVERY_TIMEOUT_SECONDS", "120")
    assert Settings().delivery_timeout_seconds == 120.0  # type: ignore[call-arg]

    monkeypatch.setenv("STAFETT_DELIVERY_TIMEOUT_SECONDS", "0")
    with pytest.raises(ValidationError):
        Settings()  # type: ignore[call-arg]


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


def test_retry_policy_defaults_and_overrides(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "STAFETT_DATABASE_URL", "postgresql://u:p@localhost:5432/stafett"
    )
    monkeypatch.setenv("STAFETT_SIGNING_SECRET", "whsec_test")
    retry_variables = (
        "STAFETT_MAX_DELIVERY_ATTEMPTS",
        "STAFETT_RETRY_INITIAL_DELAY_SECONDS",
        "STAFETT_RETRY_MAX_DELAY_SECONDS",
        "STAFETT_RETRY_BACKOFF_MULTIPLIER",
    )
    for variable in retry_variables:
        monkeypatch.delenv(variable, raising=False)

    defaults = Settings()  # type: ignore[call-arg]
    assert defaults.max_delivery_attempts == 5
    assert defaults.retry_initial_delay_seconds == 1.0
    assert defaults.retry_max_delay_seconds == 300.0
    assert defaults.retry_backoff_multiplier == 2.0

    monkeypatch.setenv("STAFETT_MAX_DELIVERY_ATTEMPTS", "8")
    monkeypatch.setenv("STAFETT_RETRY_INITIAL_DELAY_SECONDS", "3")
    monkeypatch.setenv("STAFETT_RETRY_MAX_DELAY_SECONDS", "60")
    monkeypatch.setenv("STAFETT_RETRY_BACKOFF_MULTIPLIER", "1.5")
    configured = Settings()  # type: ignore[call-arg]
    assert configured.max_delivery_attempts == 8
    assert configured.retry_initial_delay_seconds == 3.0
    assert configured.retry_max_delay_seconds == 60.0
    assert configured.retry_backoff_multiplier == 1.5


@pytest.mark.parametrize(
    ("variable", "value"),
    [
        ("STAFETT_MAX_DELIVERY_ATTEMPTS", "0"),
        ("STAFETT_RETRY_INITIAL_DELAY_SECONDS", "0"),
        ("STAFETT_RETRY_BACKOFF_MULTIPLIER", "1"),
    ],
)
def test_retry_policy_rejects_invalid_values(
    monkeypatch: pytest.MonkeyPatch,
    variable: str,
    value: str,
) -> None:
    monkeypatch.setenv(
        "STAFETT_DATABASE_URL", "postgresql://u:p@localhost:5432/stafett"
    )
    monkeypatch.setenv("STAFETT_SIGNING_SECRET", "whsec_test")
    monkeypatch.setenv(variable, value)
    with pytest.raises(ValidationError):
        Settings()  # type: ignore[call-arg]


def test_retry_policy_rejects_max_delay_below_initial(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "STAFETT_DATABASE_URL", "postgresql://u:p@localhost:5432/stafett"
    )
    monkeypatch.setenv("STAFETT_SIGNING_SECRET", "whsec_test")
    monkeypatch.setenv("STAFETT_RETRY_INITIAL_DELAY_SECONDS", "10")
    monkeypatch.setenv("STAFETT_RETRY_MAX_DELAY_SECONDS", "5")
    with pytest.raises(ValidationError):
        Settings()  # type: ignore[call-arg]
