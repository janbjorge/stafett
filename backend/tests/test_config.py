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


# ------------------------------------------------------------- email (0037)


@pytest.fixture
def _required(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(
        "STAFETT_DATABASE_URL", "postgresql://u:p@localhost:5432/stafett"
    )
    monkeypatch.setenv("STAFETT_SIGNING_SECRET", "whsec_test")
    for variable in (
        "STAFETT_RESEND_API_KEY",
        "STAFETT_EMAIL_FROM",
        "STAFETT_EMAIL_LOG_LINKS",
        "STAFETT_PUBLIC_BASE_URL",
        "STAFETT_SESSION_COOKIE_SECURE",
        "STAFETT_CLIENT_IP_HEADER",
    ):
        monkeypatch.delenv(variable, raising=False)


@pytest.mark.usefixtures("_required")
def test_email_login_is_off_until_a_provider_and_an_origin_exist(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert Settings().magic_link_login_enabled is False  # type: ignore[call-arg]

    monkeypatch.setenv("STAFETT_RESEND_API_KEY", "re_test")
    monkeypatch.setenv("STAFETT_EMAIL_FROM", "Stafett <login@stafett.dev>")
    # A provider with nowhere to point the link is still off: the URL origin is
    # not taken from the request.
    assert Settings().magic_link_login_enabled is False  # type: ignore[call-arg]

    monkeypatch.setenv("STAFETT_PUBLIC_BASE_URL", "https://stafett.dev")
    settings = Settings()  # type: ignore[call-arg]
    assert settings.magic_link_login_enabled is True
    assert "re_test" not in repr(settings.resend_api_key)


@pytest.mark.usefixtures("_required")
def test_resend_key_without_a_from_address_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("STAFETT_RESEND_API_KEY", "re_test")
    with pytest.raises(ValidationError, match="STAFETT_EMAIL_FROM"):
        Settings()  # type: ignore[call-arg]


@pytest.mark.usefixtures("_required")
def test_logging_links_cannot_be_combined_with_a_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The log stand-in writes a live credential; it is for a laptop only."""
    monkeypatch.setenv("STAFETT_RESEND_API_KEY", "re_test")
    monkeypatch.setenv("STAFETT_EMAIL_FROM", "Stafett <login@stafett.dev>")
    monkeypatch.setenv("STAFETT_EMAIL_LOG_LINKS", "true")
    with pytest.raises(ValidationError, match="development-only"):
        Settings()  # type: ignore[call-arg]


@pytest.mark.usefixtures("_required")
def test_public_base_url_must_be_absolute_and_loses_its_trailing_slash(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("STAFETT_PUBLIC_BASE_URL", "stafett.dev")
    with pytest.raises(ValidationError, match="absolute"):
        Settings()  # type: ignore[call-arg]

    monkeypatch.setenv("STAFETT_PUBLIC_BASE_URL", "https://stafett.dev/")
    assert Settings().public_base_url == "https://stafett.dev"  # type: ignore[call-arg]


# ------------------------------------------------- transport safety (0042)


@pytest.mark.usefixtures("_required")
def test_a_plaintext_public_base_url_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A login link is a credential; it does not travel in the clear."""
    monkeypatch.setenv("STAFETT_PUBLIC_BASE_URL", "http://stafett.dev")
    with pytest.raises(ValidationError, match="https"):
        Settings()  # type: ignore[call-arg]


@pytest.mark.usefixtures("_required")
@pytest.mark.parametrize(
    "url",
    ["http://localhost:8000", "http://127.0.0.1:8000", "http://[::1]:8000"],
)
def test_a_loopback_origin_may_stay_plaintext(
    monkeypatch: pytest.MonkeyPatch, url: str
) -> None:
    """A laptop has no certificate, and browsers treat loopback as secure."""
    monkeypatch.setenv("STAFETT_PUBLIC_BASE_URL", url)

    assert Settings().public_base_url == url  # type: ignore[call-arg]


@pytest.mark.usefixtures("_required")
def test_the_cookie_is_secure_when_the_origin_is_https(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("STAFETT_PUBLIC_BASE_URL", "https://stafett.dev")

    assert Settings().secure_cookies is True  # type: ignore[call-arg]


@pytest.mark.usefixtures("_required")
def test_the_cookie_is_not_secure_on_a_loopback_origin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("STAFETT_PUBLIC_BASE_URL", "http://localhost:8000")

    assert Settings().secure_cookies is False  # type: ignore[call-arg]


@pytest.mark.usefixtures("_required")
def test_the_cookie_flag_can_be_set_explicitly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """For a proxy that terminates TLS where this process cannot see it."""
    monkeypatch.setenv("STAFETT_PUBLIC_BASE_URL", "http://localhost:8000")
    monkeypatch.setenv("STAFETT_SESSION_COOKIE_SECURE", "true")

    assert Settings().secure_cookies is True  # type: ignore[call-arg]


@pytest.mark.usefixtures("_required")
def test_the_client_ip_header_is_unset_by_default() -> None:
    """Reading X-Forwarded-For unasked would let anyone reset their own counter."""
    assert Settings().client_ip_header is None  # type: ignore[call-arg]
