"""The public /llms.txt index for agents reading stafett.dev.

Follows the llmstxt.org convention: H1, a one-line blockquote summary, link
lists, and a trailing ``## Optional`` section an agent may skip.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from stafett.app import create_app, create_site_app
from stafett.config import get_settings


@pytest.fixture
def session_secret() -> str:
    return "session-test-secret-with-enough-entropy"


@pytest.fixture(autouse=True)
def _settings(monkeypatch: pytest.MonkeyPatch, session_secret: str) -> Iterator[None]:
    monkeypatch.setenv(
        "STAFETT_DATABASE_URL", "postgresql://u:p@localhost:5432/stafett"
    )
    monkeypatch.setenv("STAFETT_SIGNING_SECRET", "whsec_test")
    monkeypatch.setenv("STAFETT_OPERATOR_PASSWORD", "operator-test-password")
    monkeypatch.setenv("STAFETT_SESSION_SECRET", session_secret)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def client(session_secret: str) -> TestClient:
    return TestClient(create_app(session_secret=session_secret), follow_redirects=False)


@pytest.fixture
def body(client: TestClient) -> str:
    return client.get("/llms.txt").text


def test_llms_txt_is_served_as_plain_text_without_a_session(
    client: TestClient,
) -> None:
    # Reachable on the API app and on the site-only deployment, since either one
    # may be what answers stafett.dev.
    site = TestClient(create_site_app(), follow_redirects=False)
    for each in (client, site):
        response = each.get("/llms.txt")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/plain")
        assert "set-cookie" not in response.headers


def test_llms_txt_carries_the_conventional_structure(body: str) -> None:
    lines = body.splitlines()
    assert lines[0] == "# Stafett"
    assert lines[2].startswith("> ")
    assert "## Docs" in body
    # The skippable section stays last, so truncating at it loses nothing else.
    assert body.index("## Optional") > body.index("## Docs")


def test_llms_txt_states_the_delivery_contract_agents_get_wrong(body: str) -> None:
    assert "at-least-once" in body
    assert "webhook-id" in body
    assert "https://api.stafett.dev" in body


def test_llms_txt_publishes_when_not_to_use_stafett(body: str) -> None:
    assert "## When not to use Stafett" in body
    assert "Kafka" in body


def test_every_site_link_in_llms_txt_resolves(client: TestClient, body: str) -> None:
    """Guards against drift: a renamed or unpublished page fails here."""
    site_link = re.compile(r"https://stafett\.dev(/[^)\s]*)?")
    paths = {match.group(1) or "/" for match in site_link.finditer(body)}
    assert "/docs/getting-started" in paths, "the quickstart link went missing"
    for path in sorted(paths):
        assert client.get(path).status_code == 200, path
