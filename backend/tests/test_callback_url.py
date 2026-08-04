"""SSRF / private-network guards on callback URLs."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from stafett.adapters.queue.memory import InMemoryBackend, InMemoryDeliveryLog
from stafett.app import create_app
from stafett.domain.jobs.callback_url import assert_safe_callback_url
from stafett.domain.jobs.delivery import DeliveryDisposition, RetryPolicy
from stafett.domain.jobs.errors import UnsafeCallbackUrlError
from stafett.domain.jobs.models import Job, JobStatus, TenantId
from stafett.domain.jobs.service import DeliveryService

TENANT = TenantId("tenant-ssrf")


@pytest.mark.parametrize(
    "url",
    [
        "https://127.0.0.1/hook",
        "https://10.0.0.1/hook",
        "https://192.168.1.10/hook",
        "https://172.16.0.5/hook",
        "https://169.254.169.254/latest/meta-data",
        "https://[::1]/hook",
        "https://[fd00::1]/hook",
        "https://localhost/hook",
        "https://app.localhost/hook",
        "https://svc.internal/hook",
        "https://metadata.google.internal/computeMetadata/v1/",
        "https://user:pass@example.com/hook",
        "http://example.com/hook",
    ],
)
async def test_assert_safe_callback_url_rejects_unsafe_targets(url: str) -> None:
    with pytest.raises(UnsafeCallbackUrlError):
        await assert_safe_callback_url(url, resolve=_never_resolve)


async def test_assert_safe_callback_url_rejects_dns_to_private_ip() -> None:
    async def resolve_private(_host: str) -> list[str]:
        return ["10.1.2.3"]

    with pytest.raises(UnsafeCallbackUrlError, match="private or unsafe"):
        await assert_safe_callback_url(
            "https://evil.example/hook",
            resolve=resolve_private,
        )


async def test_assert_safe_callback_url_accepts_public_resolution() -> None:
    async def resolve_public(_host: str) -> list[str]:
        return ["93.184.216.34"]

    assert (
        await assert_safe_callback_url(
            "https://example.com/hook",
            resolve=resolve_public,
        )
        == "https://example.com/hook"
    )


async def test_assert_safe_callback_url_accepts_public_ip_literal() -> None:
    assert (
        await assert_safe_callback_url("https://1.1.1.1/hook", resolve=_never_resolve)
        == "https://1.1.1.1/hook"
    )


async def test_assert_safe_callback_url_rejects_ipv4_mapped_loopback() -> None:
    with pytest.raises(UnsafeCallbackUrlError, match="private or unsafe"):
        await assert_safe_callback_url(
            "https://[::ffff:127.0.0.1]/hook",
            resolve=_never_resolve,
        )


async def test_assert_safe_callback_url_rejects_missing_host() -> None:
    with pytest.raises(UnsafeCallbackUrlError, match="host is missing"):
        await assert_safe_callback_url("https:///hook", resolve=_never_resolve)


async def test_assert_safe_callback_url_rejects_resolve_failures() -> None:
    async def boom(_host: str) -> list[str]:
        raise OSError("nxdomain")

    async def empty(_host: str) -> list[str]:
        return []

    async def garbage(_host: str) -> list[str]:
        return ["not-an-ip"]

    for resolve in (boom, empty, garbage):
        with pytest.raises(UnsafeCallbackUrlError):
            await assert_safe_callback_url("https://example.com/hook", resolve=resolve)


def test_enqueue_rejects_private_callback_url() -> None:
    client = TestClient(create_app())
    resp = client.post("/enqueue", json={"callback_url": "https://127.0.0.1/hook"})
    assert resp.status_code == 422
    assert "private or unsafe" in resp.json()["detail"]


def test_enqueue_rejects_localhost_hostname() -> None:
    client = TestClient(create_app())
    resp = client.post("/enqueue", json={"callback_url": "https://localhost/hook"})
    assert resp.status_code == 422


def test_schedules_api_rejects_private_callback_url() -> None:
    client = TestClient(create_app())
    resp = client.post(
        "/schedules",
        json={
            "name": "ssrf",
            "cron_expression": "0 * * * *",
            "callback_url": "https://127.0.0.1/cron",
        },
    )
    assert resp.status_code == 422
    assert "private or unsafe" in resp.json()["detail"]


async def test_delivery_marks_unsafe_url_dead_without_posting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    posts: list[str] = []

    class _Client:
        async def post(self, callback_url: str, **_: Any) -> object:
            posts.append(callback_url)
            raise AssertionError("must not post to an unsafe callback")

    async def reject(_url: str, **_: Any) -> str:
        raise UnsafeCallbackUrlError("callback URL targets a private or unsafe network")

    monkeypatch.setattr(
        "stafett.domain.jobs.service.assert_safe_callback_url",
        reject,
    )

    queue = InMemoryBackend()
    job = Job(tenant_id=TENANT, callback_url="https://rebind.example/hook")
    await queue.enqueue(job)

    outcome = await DeliveryService(
        queue,
        _Client(),  # type: ignore[arg-type]
        RetryPolicy(max_attempts=5),
        InMemoryDeliveryLog(),
    ).deliver(job)

    assert outcome.disposition is DeliveryDisposition.dead
    assert posts == []
    stored = await queue.get(TENANT, job.id)
    assert stored is not None
    assert stored.status is JobStatus.dead


async def _never_resolve(_host: str) -> list[str]:
    raise AssertionError("DNS must not be consulted for this case")
