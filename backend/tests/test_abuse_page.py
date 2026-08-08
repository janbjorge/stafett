"""The public abuse page the delivery User-Agent points at (ADR 0034).

The person reading this page is a destination operator, not a customer, and
often one whose service is under load. Everything asserted here is something
they need on the page for it to be worth linking from every delivery.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from stafett.adapters.http.callbacks import USER_AGENT
from stafett.app import create_app, create_site_app
from stafett.config import get_settings
from stafett.domain.jobs.models import TENANT_HEADER

SESSION_SECRET = "session-test-secret-with-enough-entropy"
ABUSE_URL_PATH = "/abuse"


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


def _clients() -> tuple[TestClient, TestClient]:
    return (
        TestClient(create_app(session_secret=SESSION_SECRET), follow_redirects=False),
        TestClient(create_site_app(), follow_redirects=False),
    )


def test_the_user_agent_url_resolves_to_this_page() -> None:
    """A contact URL that 404s is worse than none: it reads as a decoy."""
    assert f"+https://stafett.dev{ABUSE_URL_PATH}" in USER_AGENT
    for client in _clients():
        assert client.get(ABUSE_URL_PATH).status_code == 200


def test_page_needs_no_session() -> None:
    """The reader is not a customer and will never have an account."""
    for client in _clients():
        response = client.get(ABUSE_URL_PATH)
        assert response.status_code == 200
        assert "/login" not in response.headers.get("location", "")


def test_page_gives_a_reporting_address() -> None:
    """Munged, not a bare mailto, so scrapers don't harvest a live address."""
    body = _clients()[0].get(ABUSE_URL_PATH).text
    assert "abuse [at] stafett.dev" in body
    assert "abuse@stafett.dev" not in body


def test_page_explains_how_to_identify_our_traffic() -> None:
    body = _clients()[0].get(ABUSE_URL_PATH).text
    assert TENANT_HEADER in body
    assert "webhook-id" in body
    assert "user-agent" in body


def test_page_lists_what_a_useful_report_contains() -> None:
    body = _clients()[0].get(ABUSE_URL_PATH).text
    for expected in ("UTC", "destination", "webhook-id"):
        assert expected in body, expected


def test_page_tells_the_reader_how_to_stop_it_themselves() -> None:
    """Waiting on our response must not be the only option they have."""
    body = _clients()[0].get(ABUSE_URL_PATH).text
    assert "403" in body
    assert "dead-letter" in body
    # 429 is the exception: it means slow down, and we do retry it.
    assert "429" in body


def test_page_states_we_do_not_forward_client_ip_headers() -> None:
    body = _clients()[0].get(ABUSE_URL_PATH).text
    assert "x-forwarded-for" in body


def test_page_describes_delivery_as_at_least_once() -> None:
    body = _clients()[0].get(ABUSE_URL_PATH).text
    assert "at-least-once" in body.lower()


def test_page_carries_the_shared_public_header() -> None:
    body = _clients()[0].get(ABUSE_URL_PATH).text
    assert '<header class="site-header">' in body
    assert '<a class="brand" href="/">STAFETT</a>' in body


def test_public_pages_link_to_the_abuse_page() -> None:
    """Reachable by navigation, not only by reading a request header."""
    client = _clients()[0]
    for path in ("/", "/about", "/pricing", ABUSE_URL_PATH):
        assert f'href="{ABUSE_URL_PATH}"' in client.get(path).text, path
