from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from stafett.app import create_site_app


def test_serves_the_chart_repository(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "index.yaml").write_text("apiVersion: v1\n")
    (tmp_path / "stafett-worker-0.1.0.tgz").write_bytes(b"\x1f\x8b chart")
    monkeypatch.setenv("STAFETT_CHARTS_DIR", str(tmp_path))
    client = TestClient(create_site_app())

    index = client.get("/charts/index.yaml")
    assert index.status_code == 200
    assert index.text == "apiVersion: v1\n"
    assert index.headers["cache-control"] == "no-store"
    # Shown in a browser, not downloaded.
    assert index.headers["content-type"] == "text/plain; charset=utf-8"

    chart = client.get("/charts/stafett-worker-0.1.0.tgz")
    assert chart.status_code == 200
    assert chart.content == b"\x1f\x8b chart"


@pytest.mark.parametrize("configured", [None, "missing"])
def test_no_chart_routes_without_a_directory(
    configured: str | None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if configured is None:
        monkeypatch.delenv("STAFETT_CHARTS_DIR", raising=False)
    else:
        monkeypatch.setenv("STAFETT_CHARTS_DIR", str(tmp_path / configured))
    client = TestClient(create_site_app())
    assert client.get("/charts/index.yaml").status_code == 404


def test_deployment_docs_show_the_served_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "values.yaml").write_text("image:\n  tag: served-copy\n")
    monkeypatch.setenv("STAFETT_CHARTS_DIR", str(tmp_path))
    page = TestClient(create_site_app()).get("/docs/deployment").text
    assert "served-copy" in page
    assert "values.yaml --&gt;" not in page


def test_deployment_docs_fall_back_to_the_checkout_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("STAFETT_CHARTS_DIR", raising=False)
    page = TestClient(create_site_app()).get("/docs/deployment").text
    assert "repository: ghcr.io/janbjorge/stafett" in page
