from fastapi.testclient import TestClient

from stafett import __version__
from stafett.app import create_api_app


def test_health_ok() -> None:
    client = TestClient(create_api_app())
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "version": __version__}


def test_health_is_excluded_from_openapi() -> None:
    schema = TestClient(create_api_app()).get("/openapi.json").json()
    assert "/health" not in schema["paths"]
