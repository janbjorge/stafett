from fastapi.testclient import TestClient

from stafett import __version__
from stafett.app import create_site_app


def test_health_ok() -> None:
    client = TestClient(create_site_app())
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "version": __version__}
