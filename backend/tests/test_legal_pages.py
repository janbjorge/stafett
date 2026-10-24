"""The public /terms and /privacy pages (tier 1 pre-signup minimum).

The source draft was notes/tier1-legal-drafts.md (at commit a576927).
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from stafett.app import create_site_app
from stafett.config import get_settings

SESSION_SECRET = "session-test-secret-with-enough-entropy"
TERMS_URL_PATH = "/terms"
PRIVACY_URL_PATH = "/privacy"
NAV_PATHS = ("/", "/about", "/pricing", "/abuse", TERMS_URL_PATH, PRIVACY_URL_PATH)


@pytest.fixture(autouse=True)
def _settings(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv(
        "STAFETT_DATABASE_URL", "postgresql://u:p@localhost:5432/stafett"
    )
    monkeypatch.setenv("STAFETT_SIGNING_SECRET", "whsec_test")
    monkeypatch.setenv("STAFETT_OPERATOR_PASSWORD", "operator-test-password")
    monkeypatch.setenv("STAFETT_SESSION_SECRET", SESSION_SECRET)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _client() -> TestClient:
    """The public site. These pages live nowhere else (ADR 0008)."""
    return TestClient(create_site_app(), follow_redirects=False)


def test_terms_and_privacy_need_no_session() -> None:
    client = _client()
    for path in (TERMS_URL_PATH, PRIVACY_URL_PATH):
        response = client.get(path)
        assert response.status_code == 200
        assert "/login" not in response.headers.get("location", "")
        # The site issues no cookie at all, so "needs no session" is structural.
        assert "set-cookie" not in response.headers


def test_terms_and_privacy_carry_the_shared_public_header() -> None:
    client = _client()
    for path in (TERMS_URL_PATH, PRIVACY_URL_PATH):
        body = client.get(path).text
        assert '<header class="site-header">' in body
        assert '<a class="brand" href="/">STAFETT</a>' in body


def test_terms_bans_delivering_to_destinations_you_do_not_own() -> None:
    body = _client().get(TERMS_URL_PATH).text
    assert "destinations you own" in body
    assert "abuse [at] stafett.dev" in body
    assert "abuse@stafett.dev" not in body


def test_privacy_discloses_the_session_cookie_and_no_tracking() -> None:
    body = _client().get(PRIVACY_URL_PATH).text
    assert "__Host-" in body
    assert "No analytics, advertising, or third-party tracking cookies" in body
    assert "abuse [at] stafett.dev" in body
    assert "abuse@stafett.dev" not in body


def test_public_pages_link_to_terms_and_privacy() -> None:
    """Reachable by navigation from every public page, not just each other."""
    client = _client()
    for path in NAV_PATHS:
        body = client.get(path).text
        assert f'href="{TERMS_URL_PATH}"' in body, path
        assert f'href="{PRIVACY_URL_PATH}"' in body, path
