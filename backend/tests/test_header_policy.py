"""Forward-header policy at the enqueue boundary (ADR 0034).

Stafett delivers from its own IPs, so a caller-supplied ``X-Forwarded-For``
would let one tenant forge client identity at a third party's origin. These
tests pin both the denial and, just as importantly, the near-misses that must
keep working.
"""

from __future__ import annotations

import httpx2
import pytest
from fastapi.testclient import TestClient

from stafett.app import create_app
from stafett.domain.jobs.headers import DENIED_HEADER_NAMES

Body = dict[str, str]

ENQUEUE_BODY: Body = {"url": "https://example.com/hook"}
SCHEDULE_BODY: Body = {
    "name": "spoofy",
    "cron_expression": "0 3 * * *",
    "url": "https://example.com/hook",
}
# Both endpoints share ``_validated_forward_headers``; running every case
# through both is what keeps the two schemas from drifting apart.
ENDPOINTS = (("/enqueue", ENQUEUE_BODY), ("/schedules", SCHEDULE_BODY))


def _post(
    client: TestClient, path: str, body: Body, headers: dict[str, str]
) -> httpx2.Response:
    return client.post(path, json={**body, "headers": headers})


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


@pytest.mark.parametrize("name", sorted(DENIED_HEADER_NAMES))
@pytest.mark.parametrize(("path", "body"), ENDPOINTS)
def test_denied_header_names_are_rejected(
    client: TestClient, name: str, path: str, body: Body
) -> None:
    response = _post(client, path, body, {name: "1.2.3.4"})
    assert response.status_code == 422, name
    assert "not forwardable" in response.text


@pytest.mark.parametrize(
    "name", ["X-Forwarded-For", "x-forwarded-for", "X-FORWARDED-FOR", "X-Real-IP"]
)
@pytest.mark.parametrize(("path", "body"), ENDPOINTS)
def test_denial_ignores_casing(
    client: TestClient, name: str, path: str, body: Body
) -> None:
    assert _post(client, path, body, {name: "1.2.3.4"}).status_code == 422


@pytest.mark.parametrize(
    "name",
    [
        "x-forwarded-host",
        "x-forwarded-proto",
        "x-forwarded-port",
        "x-forwarded-server",
        # Proxies keep inventing these; the prefix has to cover the unlisted
        # ones too, not just the four we happen to know about.
        "x-forwarded-anything",
    ],
)
def test_x_forwarded_prefix_is_rejected(client: TestClient, name: str) -> None:
    response = _post(client, "/enqueue", ENQUEUE_BODY, {name: "spoof"})
    assert response.status_code == 422, name
    assert "not forwardable" in response.text


@pytest.mark.parametrize(
    "name",
    [
        # No trailing dash: a substring match would wrongly reject this.
        "x-forwarded",
        "xx-forwarded-for",
        "forwarded-for",
        "my-x-forwarded-for",
        "x-real-ip-hint",
        # Legitimate and load-bearing: the docs tell callers to put remote
        # auth here.
        "authorization",
        "x-source",
        "idempotency-key",
    ],
)
@pytest.mark.parametrize(("path", "body"), ENDPOINTS)
def test_near_misses_and_ordinary_headers_are_accepted(
    client: TestClient, name: str, path: str, body: Body
) -> None:
    response = _post(client, path, body, {name: "fine"})
    assert response.status_code in (200, 201, 202), (name, response.text)


@pytest.mark.parametrize(
    "name", ["stafett-hops", "x-stafett-anything", "webhook-id", "Webhook-Signature"]
)
def test_reserved_prefixes_keep_their_own_message(
    client: TestClient, name: str
) -> None:
    """The two rules stayed distinct when the constants moved to the domain."""
    response = _post(client, "/enqueue", ENQUEUE_BODY, {name: "spoof"})
    assert response.status_code == 422, name
    assert "reserved prefix" in response.text
    assert "not forwardable" not in response.text


def test_denial_wins_over_the_size_limit(client: TestClient) -> None:
    """A header we will never forward fails for that reason, not its length."""
    response = _post(client, "/enqueue", ENQUEUE_BODY, {"x-forwarded-for": "x" * 5000})
    assert response.status_code == 422
    assert "not forwardable" in response.text
    assert "exceeds" not in response.text


def test_denied_header_among_many_valid_ones_still_rejects(
    client: TestClient,
) -> None:
    headers = {f"x-tag-{i}": "v" for i in range(49)}
    headers["cf-connecting-ip"] = "1.2.3.4"
    response = _post(client, "/enqueue", ENQUEUE_BODY, headers)
    assert response.status_code == 422
    assert "not forwardable" in response.text
