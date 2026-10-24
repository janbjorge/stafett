"""Metered usage, the price book, and the enqueue billing gate (ADR 0002).

Two numbers decide what a month costs: delivery attempts and bytes actually
delivered. Both are counted per tenant per calendar month into a single row, so
the question the enqueue path asks on every request — "is this tenant allowed
to add work?" — is one primary-key lookup rather than an aggregate over the
ledger.

The counters are meters, not an invoice. They are written outside the delivery
transaction, so a worker killed mid-attempt undercounts by the attempts it had
in flight. That is the right trade for a gate: it never over-charges, and the
free cap is a guard rail rather than an accounting boundary.

Money is integer cents everywhere. Never a float, and never Postgres ``money``,
which carries no currency and rounds to the server's ``lc_monetary``.

Checkout is a ``PaymentProvider`` port (ADR 0009), the same shape as
``EmailSender``: hosted URLs in, no vendor types. Entitlement is ``Plan`` /
``BillingStatus`` plus opaque provider ids. The meter stays here.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Protocol

from stafett.domain.jobs.models import EnqueueJob, Job, JobId, TenantId, utcnow
from stafett.domain.jobs.ports.input import JobServicePort
from stafett.domain.jobs.ports.output import UsageMeterPort
from stafett.domain.jobs.views import JobState

# The published price list (`/pricing`, notes/pricing/ at a576927). Kept here as
# the single source the dashboard and the gate both read, so a page can never
# quote a rate the gate does not enforce.
FREE_ATTEMPTS_PER_MONTH = 50_000
ATTEMPT_CENTS_PER_MILLION = 800

# Decimal GB, not GiB: the page says "per GB", and every vendor whose egress
# this resells bills decimal (notes/pricing/units.py GB_DECIMAL, at a576927).
BYTES_PER_GB = 1_000_000_000
FREE_DELIVERED_BYTES_PER_MONTH = BYTES_PER_GB
DATA_CENTS_PER_GB = 30

# A balance accrues until it reaches this before a card is charged. It defers a
# charge, it never waives one: the balance is owed either way.
CHARGE_THRESHOLD_CENTS = 200


class Plan(enum.StrEnum):
    # Hard cap. Past the free attempts a tenant is refused, never billed.
    free = "free"
    # Pay for what you use, with the free allowances still deducted first.
    metered = "metered"


class BillingStatus(enum.StrEnum):
    ok = "ok"
    # A charge the provider could not collect. Blocks new enqueues; work
    # already accepted still delivers.
    past_due = "past_due"


def billing_period(now: datetime | None = None) -> date:
    """The calendar month a moment bills into, as its first UTC day.

    UTC rather than local time so a tenant's month boundary does not move with
    the server's timezone, and every counter row lines up with every other.
    """
    moment = now if now is not None else utcnow()
    return date(moment.year, moment.month, 1)


@dataclass(frozen=True, slots=True)
class UsageTotals:
    attempts: int = 0
    delivered_bytes: int = 0


@dataclass(frozen=True, slots=True)
class PriceBook:
    free_attempts: int = FREE_ATTEMPTS_PER_MONTH
    attempt_cents_per_million: int = ATTEMPT_CENTS_PER_MILLION
    free_delivered_bytes: int = FREE_DELIVERED_BYTES_PER_MONTH
    data_cents_per_gb: int = DATA_CENTS_PER_GB
    charge_threshold_cents: int = CHARGE_THRESHOLD_CENTS

    def attempt_cents(self, attempts: int) -> int:
        billable = max(0, attempts - self.free_attempts)
        return _cents(billable * self.attempt_cents_per_million, 1_000_000)

    def data_cents(self, delivered_bytes: int) -> int:
        billable = max(0, delivered_bytes - self.free_delivered_bytes)
        return _cents(billable * self.data_cents_per_gb, BYTES_PER_GB)


def _cents(numerator: int, denominator: int) -> int:
    """Divide to the nearest whole cent, halves away from zero.

    Integer arithmetic on purpose: these are prices per million and per GB, so
    float division would leave a customer's total depending on binary rounding.
    """
    return (numerator + denominator // 2) // denominator


@dataclass(frozen=True, slots=True)
class BillingState:
    plan: Plan = Plan.free
    status: BillingStatus = BillingStatus.ok
    # Owed from earlier periods and not yet collected, because it has not
    # reached the charge threshold.
    balance_cents: int = 0
    # Opaque ids at whatever PaymentProvider is wired. Named without a
    # vendor so a provider swap does not rename columns (ADR 0009).
    provider_customer_id: str | None = None
    provider_subscription_id: str | None = None
    usage: UsageTotals = field(default_factory=UsageTotals)


@dataclass(frozen=True, slots=True)
class BillingSnapshot:
    tenant_id: TenantId
    period: date
    state: BillingState
    prices: PriceBook = field(default_factory=PriceBook)

    @property
    def plan(self) -> Plan:
        return self.state.plan

    @property
    def status(self) -> BillingStatus:
        return self.state.status

    @property
    def usage(self) -> UsageTotals:
        return self.state.usage

    @property
    def is_free_plan(self) -> bool:
        return self.state.plan is Plan.free

    @property
    def attempt_cents(self) -> int:
        # The free plan is a hard cap, so it cannot run up a bill at all: past
        # the allowance the enqueue is refused rather than charged.
        if self.is_free_plan:
            return 0
        return self.prices.attempt_cents(self.usage.attempts)

    @property
    def data_cents(self) -> int:
        if self.is_free_plan:
            return 0
        return self.prices.data_cents(self.usage.delivered_bytes)

    @property
    def accrued_cents(self) -> int:
        return self.attempt_cents + self.data_cents

    @property
    def total_owed_cents(self) -> int:
        return self.state.balance_cents + self.accrued_cents

    @property
    def charge_pending(self) -> bool:
        return self.total_owed_cents >= self.prices.charge_threshold_cents

    @property
    def free_attempts_remaining(self) -> int:
        return max(0, self.prices.free_attempts - self.usage.attempts)

    @property
    def free_attempts_used_percent(self) -> int:
        if self.prices.free_attempts <= 0:  # pragma: no cover - defensive
            return 100
        used = self.usage.attempts * 100 // self.prices.free_attempts
        return min(100, used)

    @property
    def free_attempts_used_step(self) -> int:
        """``free_attempts_used_percent`` rounded down to a multiple of 5.

        The dashboard's CSP forbids inline styles, so a meter's width is a CSS
        class and there is one class per 5% step — the same trick the overview
        sparkline uses for bar heights.
        """
        return self.free_attempts_used_percent // 5 * 5

    @property
    def is_over_free_cap(self) -> bool:
        return self.usage.attempts >= self.prices.free_attempts

    @property
    def enqueues_blocked(self) -> bool:
        if self.status is BillingStatus.past_due:
            return True
        return self.is_free_plan and self.is_over_free_cap


class BillingBlockedError(Exception):
    pass


class FreePlanExhaustedError(BillingBlockedError):
    def __init__(self, *, limit: int) -> None:
        self.limit = limit
        super().__init__(
            f"free plan cap of {limit} delivery attempts this month reached; "
            "it resets when the month rolls over"
        )


class BillingPastDueError(BillingBlockedError):
    def __init__(self, *, balance_cents: int) -> None:
        self.balance_cents = balance_cents
        super().__init__(
            f"an outstanding balance of ${balance_cents / 100:.2f} could not be "
            "charged; settle it to enqueue again"
        )


@dataclass(frozen=True, slots=True)
class Entitlement:
    """What the payment adapter is allowed to write after a verified webhook.

    No card data, no vendor types. The adapter maps a verified webhook onto
    this and ``BillingPort.apply_entitlement`` is the only writer of plan and
    provider ids.
    """

    tenant_id: TenantId
    plan: Plan
    status: BillingStatus
    provider_customer_id: str | None = None
    provider_subscription_id: str | None = None


class PaymentProvider(Protocol):
    """Hosted checkout and portal URLs. Vendor choice is a composition-root
    branch (ADR 0009); this port does not name one.
    """

    async def checkout_url(self, tenant_id: TenantId) -> str: ...

    async def portal_url(self, tenant_id: TenantId) -> str: ...


class BillingPort(UsageMeterPort, Protocol):
    """Per-tenant billing state. One lookup, because enqueue waits on it.

    Extends the delivery-side ``UsageMeterPort`` with the read the enqueue gate
    needs. An implementation therefore accepts ``record_attempt`` both with an
    explicit period and without one, defaulting to the current month.
    """

    async def state(self, tenant_id: TenantId, period: date) -> BillingState:
        """Plan, status, balance, and this period's counters.

        Returns the free-plan defaults for a tenant with no rows yet: a tenant
        exists as soon as it has a token, and nothing should have to write a
        billing row before the first enqueue can be judged.
        """
        ...

    async def apply_entitlement(self, entitlement: Entitlement) -> None:
        """Upsert plan, status, and provider ids. Does not touch the meter or
        ``balance_cents``: those are Stafett's, not the checkout vendor's.
        """
        ...


@dataclass(frozen=True, slots=True)
class BillingService:
    billing: BillingPort
    prices: PriceBook = field(default_factory=PriceBook)

    async def snapshot(
        self, tenant_id: TenantId, *, now: datetime | None = None
    ) -> BillingSnapshot:
        period = billing_period(now)
        return BillingSnapshot(
            tenant_id=tenant_id,
            period=period,
            state=await self.billing.state(tenant_id, period),
            prices=self.prices,
        )


@dataclass(frozen=True, slots=True)
class BillingGatedJobService:
    """``JobServicePort`` that refuses enqueues a tenant may not pay for.

    Deliberately only on enqueue. Work already accepted keeps delivering even
    when it takes the tenant past the cap: dropping jobs mid-flight would turn
    a billing state into lost deliveries, and the overshoot is bounded by the
    backlog the tenant had at the moment it was cut off.

    Like ADR 0004's limits this is read-then-insert, so concurrent enqueues can
    overshoot the cap by a few jobs.
    """

    inner: JobServicePort
    billing: BillingPort
    prices: PriceBook = field(default_factory=PriceBook)

    async def enqueue(self, tenant_id: TenantId, command: EnqueueJob) -> Job:
        state = await self.billing.state(tenant_id, billing_period())
        if state.status is BillingStatus.past_due:
            raise BillingPastDueError(balance_cents=state.balance_cents)
        over_cap = state.usage.attempts >= self.prices.free_attempts
        if state.plan is Plan.free and over_cap:
            raise FreePlanExhaustedError(limit=self.prices.free_attempts)
        return await self.inner.enqueue(tenant_id, command)

    async def get(self, tenant_id: TenantId, job_id: JobId) -> JobState:
        return await self.inner.get(tenant_id, job_id)

    async def delete(self, tenant_id: TenantId, job_id: JobId) -> bool:
        return await self.inner.delete(tenant_id, job_id)
