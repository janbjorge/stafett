"""Pure read-projection arithmetic: paging, health bands, sparkline scaling."""

from __future__ import annotations

import pytest

from stafett.domain.jobs.models import JobStatus, TenantId, new_job_id, utcnow
from stafett.domain.jobs.views import (
    EndpointHealth,
    Health,
    JobPage,
    JobSummary,
    StatusCounts,
    Throughput,
    ThroughputBucket,
)

TENANT = TenantId("default")


def _summary() -> JobSummary:
    now = utcnow()
    return JobSummary(
        id=new_job_id(),
        callback_url="https://api.acme.dev/hook",
        status=JobStatus.queued,
        attempts=0,
        created_at=now,
        updated_at=now,
    )


def _page(*, count: int, total: int, limit: int, offset: int) -> JobPage:
    return JobPage(
        items=[_summary() for _ in range(count)],
        total=total,
        limit=limit,
        offset=offset,
    )


def test_first_page_has_no_previous_and_reports_a_one_based_range() -> None:
    page = _page(count=25, total=4812, limit=25, offset=0)

    assert page.has_prev is False
    assert page.has_next is True
    assert (page.range_start, page.range_end) == (1, 25)


def test_middle_page_ranges_and_offsets() -> None:
    page = _page(count=25, total=4812, limit=25, offset=25)

    assert page.has_prev is True
    assert page.has_next is True
    assert (page.range_start, page.range_end) == (26, 50)
    assert page.prev_offset == 0
    assert page.next_offset == 50


def test_last_page_has_no_next() -> None:
    page = _page(count=12, total=4812, limit=25, offset=4800)

    assert page.has_next is False
    assert (page.range_start, page.range_end) == (4801, 4812)


def test_empty_page_reports_a_zero_range_rather_than_one_to_zero() -> None:
    page = _page(count=0, total=0, limit=25, offset=0)

    assert (page.range_start, page.range_end) == (0, 0)
    assert page.has_prev is False
    assert page.has_next is False


def test_prev_offset_never_goes_negative() -> None:
    assert _page(count=5, total=30, limit=25, offset=10).prev_offset == 0


def test_status_counts_total_and_lookup() -> None:
    counts = StatusCounts(
        {JobStatus.queued: 142, JobStatus.dead: 3, JobStatus.delivered: 4659}
    )

    assert counts.total == 4804
    assert counts.of(JobStatus.dead) == 3
    # A status with no rows reads as zero rather than raising.
    assert counts.of(JobStatus.retrying) == 0


@pytest.mark.parametrize(
    ("delivered", "total", "dead", "expected"),
    [
        (998, 1000, 0, Health.green),
        (941, 1000, 0, Health.amber),
        (610, 1000, 0, Health.red),
        # Any dead job is a red flag regardless of the success rate.
        (999, 1000, 2, Health.red),
        # No traffic is not a failure.
        (0, 0, 0, Health.green),
    ],
)
def test_endpoint_health_bands(
    delivered: int, total: int, dead: int, expected: Health
) -> None:
    health = EndpointHealth(
        host="api.acme.dev",
        delivered=delivered,
        total=total,
        dead=dead,
        p50_latency_ms=210,
    )
    assert health.health is expected


def test_endpoint_delivered_rate_of_an_idle_endpoint_is_full() -> None:
    idle = EndpointHealth(
        host="api.acme.dev", delivered=0, total=0, dead=0, p50_latency_ms=None
    )
    assert idle.delivered_rate == 100.0


def _throughput(counts: list[int]) -> Throughput:
    now = utcnow()
    return Throughput(
        buckets=tuple(
            ThroughputBucket(start=now, count=count) for count in counts
        )
    )


def test_sparkline_scales_to_the_windows_peak() -> None:
    throughput = _throughput([0, 5, 10])

    assert throughput.peak == 10
    bars = [throughput.height_percent(b) for b in throughput.buckets]
    assert bars == [0, 50, 100]


def test_quiet_but_nonzero_bucket_keeps_a_visible_floor() -> None:
    """A single delivery in a busy window must still be distinguishable from none."""
    throughput = _throughput([1, 1000])

    assert throughput.height_percent(throughput.buckets[0]) >= 4
    assert throughput.height_percent(throughput.buckets[1]) == 100


def test_idle_window_has_no_peak_and_flat_bars() -> None:
    throughput = _throughput([0, 0, 0])

    assert throughput.peak == 0
    assert all(throughput.height_percent(b) == 0 for b in throughput.buckets)


def test_empty_throughput_is_safe() -> None:
    assert Throughput().peak == 0
