from datetime import timedelta

import pytest

from stafett.domain.jobs import RetryPolicy, is_retryable


def test_exponential_backoff_grows_and_caps() -> None:
    policy = RetryPolicy(
        initial_delay=timedelta(seconds=2),
        max_delay=timedelta(seconds=10),
        multiplier=2,
    )

    assert policy.delay_for(1) == timedelta(seconds=2)
    assert policy.delay_for(2) == timedelta(seconds=4)
    assert policy.delay_for(3) == timedelta(seconds=8)
    assert policy.delay_for(4) == timedelta(seconds=10)


def test_backoff_rejects_invalid_attempt() -> None:
    with pytest.raises(ValueError, match="at least 1"):
        RetryPolicy().delay_for(0)


@pytest.mark.parametrize(
    ("status_code", "expected"),
    [
        (None, True),
        (200, False),
        (400, False),
        (408, False),
        (429, True),
        (500, True),
        (599, True),
    ],
)
def test_retryable_status_classification(
    status_code: int | None,
    expected: bool,
) -> None:
    assert is_retryable(status_code) is expected
