"""The public /llms.txt index for agents reading stafett.dev.

Follows the llmstxt.org convention: H1, a one-line blockquote summary, link
lists, and a trailing ``## Optional`` section an agent may skip.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from stafett.app import create_site_app
from stafett.config import get_settings

SITE_ORIGIN = "https://stafett.test"
API_ORIGIN = "https://api.stafett.test"


@pytest.fixture
def session_secret() -> str:
    return "session-test-secret-with-enough-entropy"


@pytest.fixture(autouse=True)
def _charts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # The image builds these (deploy/Dockerfile); llms.txt links to them.
    for name in ("index.yaml", "values.yaml", "values.schema.json", "install.yaml"):
        (tmp_path / name).write_text("")
    monkeypatch.setenv("STAFETT_CHARTS_DIR", str(tmp_path))


@pytest.fixture(autouse=True)
def _settings(monkeypatch: pytest.MonkeyPatch, session_secret: str) -> Iterator[None]:
    monkeypatch.setenv(
        "STAFETT_DATABASE_URL", "postgresql://u:p@localhost:5432/stafett"
    )
    monkeypatch.setenv("STAFETT_OPERATOR_PASSWORD", "operator-test-password")
    monkeypatch.setenv("STAFETT_SESSION_SECRET", session_secret)
    monkeypatch.setenv("STAFETT_SITE_BASE_URL", SITE_ORIGIN)
    monkeypatch.setenv("STAFETT_APP_BASE_URL", "https://app.stafett.test")
    monkeypatch.setenv("STAFETT_API_BASE_URL", API_ORIGIN)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def client() -> TestClient:
    """The public site: llms.txt indexes that origin and lives on it."""
    return TestClient(create_site_app(), follow_redirects=False)


@pytest.fixture
def body(client: TestClient) -> str:
    return client.get("/llms.txt").text


def test_llms_txt_is_served_as_plain_text_without_a_session(
    client: TestClient,
) -> None:
    response = client.get("/llms.txt")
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
    # Self-hosted: there is no Stafett API origin to name (ADR 0001).
    assert API_ORIGIN not in body


def test_llms_txt_publishes_when_not_to_use_stafett(body: str) -> None:
    assert "## When not to use Stafett" in body
    assert "Kafka" in body


def test_every_link_in_llms_txt_resolves(body: str) -> None:
    """Guards against drift: a renamed or unpublished page fails here."""
    # Markdown links only: the prose also names the API base URL, and that is
    # an origin rather than a page.
    link = re.compile(rf"\]\({re.escape(SITE_ORIGIN)}(/[^)\s]*)?\)")
    paths = {match.group(1) or "/" for match in link.finditer(body)}
    assert "/docs/getting-started" in paths, "the quickstart link went missing"
    client = TestClient(create_site_app(), follow_redirects=False)
    for path in sorted(paths):
        assert client.get(path).status_code == 200, f"{SITE_ORIGIN}{path}"
