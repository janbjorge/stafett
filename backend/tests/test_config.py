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


def test_settings_require_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("STAFETT_DATABASE_URL", raising=False)
    with pytest.raises(ValidationError):
        Settings()  # type: ignore[call-arg]


# ------------------------------------------------------------- email (0037)


@pytest.fixture
def _required(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(
        "STAFETT_DATABASE_URL", "postgresql://u:p@localhost:5432/stafett"
    )
    for variable in (
        "STAFETT_RESEND_API_KEY",
        "STAFETT_EMAIL_FROM",
        "STAFETT_EMAIL_LOG_LINKS",
        "STAFETT_APP_BASE_URL",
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

    monkeypatch.setenv("STAFETT_APP_BASE_URL", "https://stafett.dev")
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
def test_app_base_url_must_be_absolute_and_loses_its_trailing_slash(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("STAFETT_APP_BASE_URL", "stafett.dev")
    with pytest.raises(ValidationError, match="absolute"):
        Settings()  # type: ignore[call-arg]

    monkeypatch.setenv("STAFETT_APP_BASE_URL", "https://stafett.dev/")
    assert Settings().app_base_url == "https://stafett.dev"  # type: ignore[call-arg]


# ------------------------------------------------- transport safety (0042)


@pytest.mark.usefixtures("_required")
def test_a_plaintext_origin_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A login link is a credential; it does not travel in the clear."""
    monkeypatch.setenv("STAFETT_APP_BASE_URL", "http://stafett.dev")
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
    monkeypatch.setenv("STAFETT_APP_BASE_URL", url)

    assert Settings().app_base_url == url  # type: ignore[call-arg]


@pytest.mark.usefixtures("_required")
def test_the_cookie_is_secure_when_the_origin_is_https(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("STAFETT_APP_BASE_URL", "https://stafett.dev")

    assert Settings().secure_cookies is True  # type: ignore[call-arg]


@pytest.mark.usefixtures("_required")
def test_the_cookie_is_not_secure_on_a_loopback_origin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("STAFETT_APP_BASE_URL", "http://localhost:8000")

    assert Settings().secure_cookies is False  # type: ignore[call-arg]


@pytest.mark.usefixtures("_required")
def test_the_cookie_flag_can_be_set_explicitly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """For a proxy that terminates TLS where this process cannot see it."""
    monkeypatch.setenv("STAFETT_APP_BASE_URL", "http://localhost:8000")
    monkeypatch.setenv("STAFETT_SESSION_COOKIE_SECURE", "true")

    assert Settings().secure_cookies is True  # type: ignore[call-arg]


@pytest.mark.usefixtures("_required")
def test_the_client_ip_header_is_unset_by_default() -> None:
    """Reading X-Forwarded-For unasked would let anyone reset their own counter."""
    assert Settings().client_ip_header is None  # type: ignore[call-arg]
