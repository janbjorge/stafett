"""Metered usage, the price book, and the enqueue billing gate (ADR 0002)."""

from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, date, datetime

import pytest
from fastapi.testclient import TestClient

from stafett.adapters.persistence.billing import MemoryBillingRepository
from stafett.adapters.queue import InMemoryBackend
from stafett.app import Services, build_services, create_api_app, create_control_app
from stafett.config import get_settings
from stafett.domain.billing import (
    BYTES_PER_GB,
    BillingGatedJobService,
    BillingPastDueError,
    BillingService,
    BillingSnapshot,
    BillingState,
    BillingStatus,
    Entitlement,
    FreePlanExhaustedError,
    Plan,
    PriceBook,
    UsageTotals,
    billing_period,
)
from stafett.domain.jobs.delivery import CallbackResult, RetryPolicy
from stafett.domain.jobs.models import DEFAULT_TENANT_ID, EnqueueJob, Job, TenantId
from stafett.domain.jobs.service import DeliveryService, JobService

OPERATOR_PASSWORD = "operator-test-password"
SESSION_SECRET = "session-test-secret-with-enough-entropy"

PRICES = PriceBook()
TENANT = TenantId("ten_000000000001")


@pytest.fixture(autouse=True)
def _control_plane_settings(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv(
        "STAFETT_DATABASE_URL", "postgresql://u:p@localhost:5432/stafett"
    )
    monkeypatch.setenv("STAFETT_SIGNING_SECRET", "whsec_test")
    monkeypatch.setenv("STAFETT_OPERATOR_PASSWORD", OPERATOR_PASSWORD)
    monkeypatch.setenv("STAFETT_SESSION_SECRET", SESSION_SECRET)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _snapshot(
    *,
    plan: Plan = Plan.metered,
    status: BillingStatus = BillingStatus.ok,
    attempts: int = 0,
    delivered_bytes: int = 0,
    balance_cents: int = 0,
) -> BillingSnapshot:
    return BillingSnapshot(
        tenant_id=TENANT,
        period=date(2026, 8, 1),
        state=BillingState(
            plan=plan,
            status=status,
            balance_cents=balance_cents,
            usage=UsageTotals(attempts=attempts, delivered_bytes=delivered_bytes),
        ),
    )


# ------------------------------------------------------------------- pricing


def test_the_free_allowance_is_deducted_before_anything_is_charged() -> None:
    assert PRICES.attempt_cents(PRICES.free_attempts) == 0
    assert PRICES.attempt_cents(PRICES.free_attempts - 1) == 0
    # One million billable attempts at $8.00/M, allowance on top.
    assert PRICES.attempt_cents(PRICES.free_attempts + 1_000_000) == 800

    assert PRICES.data_cents(BYTES_PER_GB) == 0
    assert PRICES.data_cents(2 * BYTES_PER_GB) == 30


def test_prices_round_to_the_nearest_whole_cent() -> None:
    # 100k billable attempts is $0.80; the odd 625 attempts is half a cent and
    # rounds up rather than truncating a customer's fraction away.
    assert PRICES.attempt_cents(PRICES.free_attempts + 100_000) == 80
    assert PRICES.attempt_cents(PRICES.free_attempts + 625) == 1
    assert PRICES.attempt_cents(PRICES.free_attempts + 624) == 0


def test_the_published_example_month_matches_the_pricing_page() -> None:
    """100,000 messages at ~1.15 attempts each is the page's $0.52 row."""
    snapshot = _snapshot(attempts=115_000, delivered_bytes=115_000 * 2048)
    assert snapshot.attempt_cents == 52
    # 235 MB of payload, comfortably inside the free GB.
    assert snapshot.data_cents == 0
    assert snapshot.accrued_cents == 52


def test_the_free_plan_can_never_run_up_a_bill() -> None:
    """The cap is a refusal, not an overage: a free tenant owes nothing."""
    snapshot = _snapshot(
        plan=Plan.free,
        attempts=PRICES.free_attempts * 10,
        delivered_bytes=50 * BYTES_PER_GB,
    )
    assert snapshot.accrued_cents == 0
    assert snapshot.total_owed_cents == 0
    assert snapshot.is_over_free_cap


def test_a_deferred_balance_is_still_owed() -> None:
    """Accruing waits for the threshold; it does not waive the amount."""
    snapshot = _snapshot(attempts=PRICES.free_attempts + 100_000, balance_cents=104)
    assert snapshot.accrued_cents == 80
    assert snapshot.total_owed_cents == 184
    assert not snapshot.charge_pending

    over = _snapshot(attempts=PRICES.free_attempts + 100_000, balance_cents=150)
    assert over.total_owed_cents == 230
    assert over.charge_pending


def test_the_meter_bar_step_stays_inside_the_available_css_classes() -> None:
    empty = _snapshot(plan=Plan.free)
    assert empty.free_attempts_used_step == 0
    assert empty.free_attempts_remaining == PRICES.free_attempts

    part = _snapshot(plan=Plan.free, attempts=PRICES.free_attempts // 2)
    assert part.free_attempts_used_percent == 50
    assert part.free_attempts_used_step == 50

    # Past the cap the percentage clamps rather than overflowing the bar.
    over = _snapshot(plan=Plan.free, attempts=PRICES.free_attempts * 3)
    assert over.free_attempts_used_percent == 100
    assert over.free_attempts_used_step == 100
    assert over.free_attempts_remaining == 0


def test_the_period_is_the_first_utc_day_of_the_month() -> None:
    assert billing_period(datetime(2026, 8, 31, 23, 59, tzinfo=UTC)) == date(2026, 8, 1)
    assert billing_period(datetime(2026, 9, 1, 0, 0, tzinfo=UTC)) == date(2026, 9, 1)


# ---------------------------------------------------------------- the gate


async def _gated(repository: MemoryBillingRepository) -> BillingGatedJobService:
    return BillingGatedJobService(JobService(InMemoryBackend()), repository)


async def test_a_free_tenant_enqueues_until_the_cap_then_is_refused() -> None:
    repository = MemoryBillingRepository()
    service = await _gated(repository)
    command = EnqueueJob(url="https://customer.example/hook")

    assert await service.enqueue(TENANT, command)

    period = billing_period()
    for _ in range(PRICES.free_attempts):
        await repository.record_attempt(TENANT, period, delivered_bytes=0)

    with pytest.raises(FreePlanExhaustedError) as refused:
        await service.enqueue(TENANT, command)
    assert refused.value.limit == PRICES.free_attempts


async def test_the_cap_does_not_apply_to_a_metered_tenant() -> None:
    repository = MemoryBillingRepository()
    repository.set_account(TENANT, plan=Plan.metered)
    service = await _gated(repository)

    period = billing_period()
    for _ in range(PRICES.free_attempts):
        await repository.record_attempt(TENANT, period, delivered_bytes=0)

    assert await service.enqueue(TENANT, EnqueueJob(url="https://customer.example/x"))


async def test_an_uncollected_balance_blocks_new_enqueues() -> None:
    repository = MemoryBillingRepository()
    repository.set_account(
        TENANT, plan=Plan.metered, status=BillingStatus.past_due, balance_cents=250
    )
    service = await _gated(repository)

    with pytest.raises(BillingPastDueError) as refused:
        await service.enqueue(TENANT, EnqueueJob(url="https://customer.example/x"))
    assert refused.value.balance_cents == 250


async def test_a_counter_from_another_month_does_not_block_this_one() -> None:
    repository = MemoryBillingRepository()
    service = await _gated(repository)

    stale = date(2020, 1, 1)
    for _ in range(PRICES.free_attempts):
        await repository.record_attempt(TENANT, stale, delivered_bytes=0)

    assert await service.enqueue(TENANT, EnqueueJob(url="https://customer.example/x"))


# --------------------------------------------------------------- the meter


class _StubCallbacks:
    """Callback client that reports a fixed body size."""

    def __init__(self, request_bytes: int) -> None:
        self.request_bytes = request_bytes

    async def post(self, url: str, **_: object) -> CallbackResult:
        return CallbackResult(status_code=200, request_bytes=self.request_bytes)


async def test_every_delivery_attempt_is_metered_with_the_bytes_it_sent() -> None:
    repository = MemoryBillingRepository()
    backend = InMemoryBackend()
    delivery = DeliveryService(
        backend,
        _StubCallbacks(2048),
        RetryPolicy(),
        meter=repository,
    )

    job = Job(tenant_id=TENANT, url="https://customer.example/hook", payload={"a": 1})
    await backend.enqueue(job)
    await delivery.deliver(job)
    await delivery.deliver(job)

    state = await repository.state(TENANT, billing_period())
    assert state.usage.attempts == 2
    # Retries resend the body, so the second attempt's bytes count again.
    assert state.usage.delivered_bytes == 4096


async def test_an_attempt_that_never_left_is_metered_without_data() -> None:
    repository = MemoryBillingRepository()
    backend = InMemoryBackend()
    delivery = DeliveryService(
        backend,
        _StubCallbacks(0),
        RetryPolicy(),
        meter=repository,
    )

    job = Job(tenant_id=TENANT, url="https://customer.example/hook")
    await backend.enqueue(job)
    await delivery.deliver(job)

    state = await repository.state(TENANT, billing_period())
    assert state.usage.attempts == 1
    assert state.usage.delivered_bytes == 0


async def test_delivery_still_works_with_no_meter_wired() -> None:
    backend = InMemoryBackend()
    delivery = DeliveryService(backend, _StubCallbacks(10), RetryPolicy())
    job = Job(tenant_id=TENANT, url="https://customer.example/hook")
    await backend.enqueue(job)

    outcome = await delivery.deliver(job)
    assert outcome.delivered_bytes == 10


# ------------------------------------------------------------------ the API


def _client(services: Services | None = None, **kwargs: object) -> TestClient:
    return TestClient(
        create_control_app(
            services if services is not None else build_services(**kwargs),  # type: ignore[arg-type]
            session_secret=SESSION_SECRET,
        ),
        follow_redirects=False,
    )


def _api(**kwargs: object) -> TestClient:
    """The job API on its own origin (ADR 0008)."""
    return TestClient(
        create_api_app(build_services(**kwargs)),  # type: ignore[arg-type]
        follow_redirects=False,
    )


def _logged_in(**kwargs: object) -> TestClient:
    client = _client(None, **kwargs)
    csrf = _csrf_from(client.get("/login").text)
    assert (
        client.post(
            "/login", data={"password": OPERATOR_PASSWORD, "csrf": csrf}
        ).status_code
        == 303
    )
    return client


def _csrf_from(html: str) -> str:
    match = re.search(r'name="csrf" value="([^"]+)"', html)
    assert match is not None, "no CSRF token rendered"
    return match.group(1)


async def test_enqueue_reports_the_free_cap_as_429_and_a_balance_as_402() -> None:
    repository = MemoryBillingRepository()
    period = billing_period()
    for _ in range(PRICES.free_attempts):
        await repository.record_attempt(DEFAULT_TENANT_ID, period, delivered_bytes=0)

    client = _api(billing=repository)
    body = {"url": "https://customer.example/hook", "payload": {"a": 1}}

    capped = client.post("/enqueue", json=body)
    assert capped.status_code == 429
    assert "free plan cap" in capped.json()["detail"]

    repository.set_account(
        DEFAULT_TENANT_ID,
        plan=Plan.metered,
        status=BillingStatus.past_due,
        balance_cents=250,
    )
    unpaid = client.post("/enqueue", json=body)
    assert unpaid.status_code == 402
    assert "$2.50" in unpaid.json()["detail"]


# ------------------------------------------------------------------ the page


def test_billing_page_needs_a_session() -> None:
    assert _client().get("/profile").status_code == 303


async def test_billing_page_shows_the_month_and_links_from_the_sidebar() -> None:
    repository = MemoryBillingRepository()
    repository.set_account(DEFAULT_TENANT_ID, plan=Plan.metered)
    period = billing_period()
    for _ in range(3):
        await repository.record_attempt(
            DEFAULT_TENANT_ID, period, delivered_bytes=1_000_000
        )

    page = _logged_in(billing=repository).get("/profile")
    assert page.status_code == 200
    assert 'href="/profile"' in page.text
    assert "Metered" in page.text
    assert "3.00 MB" in page.text
    # Below the free allowances, so nothing is owed yet.
    assert "$0.00" in page.text
    # No provider is connected, and the page has to say so.
    assert "nothing here can charge a card" in page.text


async def test_billing_page_warns_a_capped_free_tenant() -> None:
    repository = MemoryBillingRepository()
    period = billing_period()
    for _ in range(PRICES.free_attempts):
        await repository.record_attempt(DEFAULT_TENANT_ID, period, delivered_bytes=0)

    page = _logged_in(billing=repository).get("/profile")
    assert page.status_code == 200
    assert "meter-w-100" in page.text
    assert 'refused with <span class="mono">429</span>' in page.text


def test_a_staff_session_has_no_delete_account_button() -> None:
    page = _logged_in().get("/profile")
    assert page.status_code == 200
    assert "Delete my account" not in page.text
    assert "internal staff access" in page.text


async def test_the_page_and_the_gate_read_the_same_meter() -> None:
    repository = MemoryBillingRepository()
    service = BillingService(repository)
    period = billing_period()
    await repository.record_attempt(TENANT, period, delivered_bytes=42)

    snapshot = await service.snapshot(TENANT)
    assert snapshot.usage == UsageTotals(attempts=1, delivered_bytes=42)
    assert snapshot.period == period


async def test_apply_entitlement_writes_plan_without_touching_the_meter() -> None:
    repository = MemoryBillingRepository()
    period = billing_period()
    await repository.record_attempt(TENANT, period, delivered_bytes=100)
    repository.set_account(TENANT, balance_cents=250)

    await repository.apply_entitlement(
        Entitlement(
            tenant_id=TENANT,
            plan=Plan.metered,
            status=BillingStatus.ok,
            provider_customer_id="cus_example",
            provider_subscription_id="sub_example",
        )
    )

    state = await repository.state(TENANT, period)
    assert state.plan is Plan.metered
    assert state.provider_customer_id == "cus_example"
    assert state.provider_subscription_id == "sub_example"
    assert state.balance_cents == 250
    assert state.usage == UsageTotals(attempts=1, delivered_bytes=100)
