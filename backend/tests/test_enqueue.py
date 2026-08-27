import uuid

from fastapi.testclient import TestClient

from stafett.app import create_api_app
from stafett.domain.jobs import JobId


def test_enqueue_returns_202_with_status_url() -> None:
    client = TestClient(create_api_app())
    resp = client.post(
        "/enqueue",
        json={"url": "https://example.com/hook", "payload": {"x": 1}},
    )
    assert resp.status_code == 202
    body = resp.json()
    assert body["status"] == "queued"
    assert body["status_url"] == f"/jobs/{body['id']}"


def test_enqueue_rejects_bad_url() -> None:
    client = TestClient(create_api_app())
    resp = client.post("/enqueue", json={"url": "not-a-url"})
    assert resp.status_code == 422


def test_enqueue_requires_https_callback() -> None:
    client = TestClient(create_api_app())
    resp = client.post("/enqueue", json={"url": "http://example.com/hook"})
    assert resp.status_code == 422


def test_enqueue_rejects_oversized_payload() -> None:
    client = TestClient(create_api_app())
    resp = client.post(
        "/enqueue",
        json={
            "url": "https://example.com/hook",
            "payload": {"blob": "x" * 1_100_000},
        },
    )
    assert resp.status_code == 422


def test_enqueue_accepts_payload_just_under_limit() -> None:
    client = TestClient(create_api_app())
    resp = client.post(
        "/enqueue",
        json={
            "url": "https://example.com/hook",
            "payload": {"blob": "x" * 1_000_000},
        },
    )
    assert resp.status_code == 202


def test_enqueue_rejects_too_many_headers() -> None:
    client = TestClient(create_api_app())
    resp = client.post(
        "/enqueue",
        json={
            "url": "https://example.com/hook",
            "headers": {f"x-{i}": "v" for i in range(51)},
        },
    )
    assert resp.status_code == 422


def test_status_roundtrip_and_missing() -> None:
    client = TestClient(create_api_app())
    job_id = client.post("/enqueue", json={"url": "https://example.com/hook"}).json()[
        "id"
    ]

    ok = client.get(f"/jobs/{job_id}")
    assert ok.status_code == 200
    assert ok.json()["status"] == "queued"
    assert ok.json()["attempts"] == 0

    missing = client.get(f"/jobs/{JobId(uuid.uuid4())}")
    assert missing.status_code == 404


def test_enqueue_rejects_oversized_header_value() -> None:
    client = TestClient(create_api_app())
    resp = client.post(
        "/enqueue",
        json={
            "url": "https://example.com/hook",
            "headers": {"x-big": "v" * 5_000},
        },
    )
    assert resp.status_code == 422
