"""No log record carries a destination URL."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from datetime import timedelta

import httpx2
import pytest

from stafett_worker.delivery import Deliverer
from stafett_worker.envelope import DeliveryEnvelope
from stafett_worker.main import configure_logging
from stafett_worker.policy import RetryPolicy

MARKER = "marker-7f3a"


@pytest.fixture
def restore_logging() -> Iterator[None]:
    root = logging.getLogger()
    httpx2_logger = logging.getLogger("httpx2")
    levels = (root.level, httpx2_logger.level)
    yield
    root.setLevel(levels[0])
    httpx2_logger.setLevel(levels[1])


def test_extra_fields_follow_the_message(monkeypatch: pytest.MonkeyPatch) -> None:
    root = logging.getLogger()
    monkeypatch.setattr(root, "handlers", [])  # basicConfig is a no-op with handlers
    monkeypatch.setattr(root, "level", root.level)
    configure_logging()
    formatter = root.handlers[0].formatter
    assert formatter is not None
    record = logging.LogRecord("t", logging.INFO, "f.py", 1, "attempt", None, None)
    record.job_id = 42
    line = formatter.format(record)
    assert "job_id=42" in line
    assert line.count("=") == 1


@pytest.mark.usefixtures("restore_logging")
async def test_a_delivery_logs_no_destination_url(
    caplog: pytest.LogCaptureFixture,
) -> None:
    configure_logging()
    caplog.set_level(logging.INFO)  # basicConfig is a no-op under pytest's handlers
    policy = RetryPolicy(
        max_attempts=3,
        initial_delay=timedelta(seconds=1),
        max_delay=timedelta(seconds=3),
        multiplier=2.0,
    )
    async with httpx2.AsyncClient(
        transport=httpx2.MockTransport(lambda _: httpx2.Response(204))
    ) as client:
        await Deliverer(
            client=client,
            signer=None,
            policy=policy,
            deadline=timedelta(seconds=30),
        ).deliver(
            DeliveryEnvelope.new(
                url=f"https://hooks.example.test/{MARKER}",
                payload="{}",
                headers={},
            ),
            attempt=1,
        )

    for record in caplog.records:
        assert MARKER not in record.getMessage()
        assert MARKER not in str(record.args)
