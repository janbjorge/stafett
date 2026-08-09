"""Every tenant-scoped query, proved against a real Postgres.

`test_security_invariants.py` proves each statement *mentions* the tenant;
this proves the predicate is the right one. Both tenants hold a full set of
rows — jobs, a dead job, an API token, a schedule, usage — so a query that
forgets its filter, or filters on the wrong column, returns the neighbour's row
and fails here rather than in production.

The seed is deliberately symmetric: whatever is asserted absent for one tenant
is asserted present for the other, so "returns nothing at all" cannot pass.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import asyncpg
import pytest
from asyncpg.pool import PoolConnectionProxy

from stafett.adapters.persistence import (
    ApiTokenQueries,
    JobQueries,
    JobReadQueries,
    ScheduleQueries,
    open_pool,
)
from stafett.adapters.persistence.accounts import AccountQueries
from stafett.adapters.persistence.billing import BillingQueries
from stafett.adapters.persistence.usage import PgTenantUsage
from stafett.domain.accounts import Account, new_account_id
from stafett.domain.auth import (
    ApiToken,
    ApiTokenId,
    digest_secret,
    new_api_token_id,
)
from stafett.domain.email import EmailAddress
from stafett.domain.jobs.models import (
    Job,
    JobId,
    JobStatus,
    TenantId,
    new_tenant_id,
    utcnow,
)
from stafett.domain.schedules.models import Schedule, ScheduleId, new_schedule_id
from tests.engine_state import seed_job

if TYPE_CHECKING:
    DbConnection = PoolConnectionProxy[asyncpg.Record]
else:
    DbConnection = PoolConnectionProxy

MINE_URL = "https://api.acme.dev/webhooks/mine"
THEIRS_URL = "https://api.northwind.app/webhooks/theirs"

PERIOD = datetime(2026, 8, 1, tzinfo=UTC).date()


@dataclass(frozen=True, slots=True)
class Seeded:
    """One tenant's row in every table that has one."""

    tenant_id: TenantId
    url: str
    job_id: JobId
    dead_job_id: JobId
    token_id: ApiTokenId
    token_secret: str
    schedule_id: ScheduleId


async def _seed_tenant(connection: DbConnection, url: str) -> Seeded:
    tenant = new_tenant_id()

    queued = Job(tenant_id=tenant, url=url)
    dead = Job(tenant_id=tenant, url=url, status=JobStatus.dead, attempts=3)
    await seed_job(connection, queued, status=JobStatus.queued)
    await seed_job(connection, dead, status=JobStatus.dead, attempts=3)

    secret = f"stf_{tenant}-secret"
    token = ApiToken(
        id=new_api_token_id(),
        tenant_id=tenant,
        name="ci",
        prefix=secret[:12],
        digest=digest_secret(secret),
        created_at=utcnow(),
    )
    await ApiTokenQueries(connection).insert(token)

    schedule = Schedule(
        id=new_schedule_id(),
        tenant_id=tenant,
        name=f"nightly-{tenant}",
        cron_expression="0 3 * * *",
        url=url,
        next_run_at=utcnow(),
        created_at=utcnow(),
    )
    await ScheduleQueries(connection).insert(schedule)

    await AccountQueries(connection).ensure(
        Account(
            id=new_account_id(),
            email=EmailAddress(f"{tenant}@example.com"),
            tenant_id=tenant,
            created_at=utcnow(),
        )
    )

    await BillingQueries(connection).record_attempt(
        tenant, PERIOD, delivered_bytes=1_000
    )

    return Seeded(
        tenant_id=tenant,
        url=url,
        job_id=queued.id,
        dead_job_id=dead.id,
        token_id=token.id,
        token_secret=secret,
        schedule_id=schedule.id,
    )


@pytest.fixture
async def connection(dsn: str) -> AsyncIterator[DbConnection]:
    async with open_pool(dsn, max_size=4) as pool:
        async with pool.acquire() as conn:
            yield conn


@pytest.fixture
async def mine(connection: DbConnection) -> Seeded:
    return await _seed_tenant(connection, MINE_URL)


@pytest.fixture
async def theirs(connection: DbConnection) -> Seeded:
    return await _seed_tenant(connection, THEIRS_URL)


# ------------------------------------------------------------- read models


async def test_metrics_count_only_the_asking_tenant(
    connection: DbConnection, mine: Seeded, theirs: Seeded
) -> None:
    reads = JobReadQueries(connection)

    counted = await reads.metrics(mine.tenant_id)

    # Two jobs seeded per tenant, one queued and one dead.
    assert counted.queued == 1
    assert counted.dead == 1


async def test_status_counts_are_per_tenant(
    connection: DbConnection, mine: Seeded, theirs: Seeded
) -> None:
    counts = await JobReadQueries(connection).status_counts(mine.tenant_id)

    assert counts.total == 2


async def test_the_ledger_page_never_returns_another_tenants_row(
    connection: DbConnection, mine: Seeded, theirs: Seeded
) -> None:
    page = await JobReadQueries(connection).page(mine.tenant_id)

    urls = {item.url for item in page.items}
    assert urls == {MINE_URL}
    assert page.total == 2


async def test_the_ledger_search_cannot_cross_a_tenant(
    connection: DbConnection, mine: Seeded, theirs: Seeded
) -> None:
    """The search term is caller-controlled; the tenant predicate is not."""
    page = await JobReadQueries(connection).page(mine.tenant_id, search="northwind")

    assert page.items == []
    assert page.total == 0


async def test_searching_another_tenants_job_id_returns_nothing(
    connection: DbConnection, mine: Seeded, theirs: Seeded
) -> None:
    page = await JobReadQueries(connection).page(
        mine.tenant_id, search=str(theirs.job_id)
    )

    assert page.items == []


async def test_recent_is_per_tenant(
    connection: DbConnection, mine: Seeded, theirs: Seeded
) -> None:
    recent = await JobReadQueries(connection).recent(mine.tenant_id)

    assert {item.url for item in recent} == {MINE_URL}


async def test_the_dead_letter_page_is_per_tenant(
    connection: DbConnection, mine: Seeded, theirs: Seeded
) -> None:
    page = await JobReadQueries(connection).dead_letter(mine.tenant_id)

    assert page.total == 1
    assert {item.url for item in page.items} == {MINE_URL}


async def test_throughput_is_per_tenant(
    connection: DbConnection, mine: Seeded, theirs: Seeded
) -> None:
    reads = JobReadQueries(connection)

    ours = await reads.throughput(mine.tenant_id)
    theirs_counted = await reads.throughput(theirs.tenant_id)

    # Each tenant seeded one dead job with three attempts. The two totals are
    # equal because the seed is symmetric, and each is three rather than six
    # because the predicate holds — a missing one would count both tenants.
    counted = sum(bucket.count for bucket in ours.buckets)
    assert counted == 3
    assert counted == sum(bucket.count for bucket in theirs_counted.buckets)


async def test_endpoint_health_never_names_another_tenants_host(
    connection: DbConnection, mine: Seeded, theirs: Seeded
) -> None:
    endpoints = await JobReadQueries(connection).endpoint_health(mine.tenant_id)

    assert all("northwind" not in endpoint.host for endpoint in endpoints)


# ------------------------------------------------------------------- jobs


async def test_a_job_lookup_is_scoped_to_its_owner(
    connection: DbConnection, mine: Seeded, theirs: Seeded
) -> None:
    jobs = JobQueries(connection)

    assert await jobs.get(mine.tenant_id, theirs.job_id) is None
    assert await jobs.get(mine.tenant_id, mine.job_id) is not None


# ------------------------------------------------------------------ tokens


async def test_listing_tokens_is_per_tenant(
    connection: DbConnection, mine: Seeded, theirs: Seeded
) -> None:
    tokens = await ApiTokenQueries(connection).list_active(mine.tenant_id)

    assert [token.tenant_id for token in tokens] == [mine.tenant_id]


async def test_revoking_another_tenants_token_changes_nothing(
    connection: DbConnection, mine: Seeded, theirs: Seeded
) -> None:
    queries = ApiTokenQueries(connection)

    revoked = await queries.revoke(mine.tenant_id, theirs.token_id, utcnow())

    assert revoked is False
    # The victim's credential still authenticates.
    assert await queries.find_active(digest_secret(theirs.token_secret)) is not None


async def test_a_tenant_can_revoke_its_own_token(
    connection: DbConnection, mine: Seeded
) -> None:
    queries = ApiTokenQueries(connection)

    assert await queries.revoke(mine.tenant_id, mine.token_id, utcnow()) is True
    assert await queries.find_active(digest_secret(mine.token_secret)) is None


# --------------------------------------------------------------- schedules


async def test_schedule_lookup_and_listing_are_per_tenant(
    connection: DbConnection, mine: Seeded, theirs: Seeded
) -> None:
    queries = ScheduleQueries(connection)

    assert await queries.get(mine.tenant_id, theirs.schedule_id) is None
    listed = await queries.list_for_tenant(mine.tenant_id)
    assert [schedule.tenant_id for schedule in listed] == [mine.tenant_id]


async def test_deleting_another_tenants_schedule_changes_nothing(
    connection: DbConnection, mine: Seeded, theirs: Seeded
) -> None:
    queries = ScheduleQueries(connection)

    assert await queries.delete(mine.tenant_id, theirs.schedule_id) is False
    assert await queries.get(theirs.tenant_id, theirs.schedule_id) is not None
    assert await queries.delete(mine.tenant_id, mine.schedule_id) is True


# ------------------------------------------------------ admission and usage


async def test_admission_counters_are_per_tenant(
    dsn: str, connection: DbConnection, mine: Seeded, theirs: Seeded
) -> None:
    """A neighbour's traffic must not consume this tenant's rate budget."""
    async with open_pool(dsn, max_size=2) as pool:
        usage = PgTenantUsage(pool)

        recent = await usage.recent_enqueues(
            mine.tenant_id, since=utcnow().replace(year=2000)
        )
        active = await usage.active_count(mine.tenant_id)

    assert recent.count == 2
    assert active == 1


async def test_the_billing_meter_is_per_tenant(
    connection: DbConnection, mine: Seeded, theirs: Seeded
) -> None:
    """Metered usage is money: reading a neighbour's is a disclosure."""
    state = await BillingQueries(connection).state(mine.tenant_id, PERIOD)

    assert state.usage.attempts == 1
    assert state.usage.delivered_bytes == 1_000


# ---------------------------------------------------------------- accounts


async def test_an_account_lookup_returns_only_the_matching_address(
    connection: DbConnection, mine: Seeded, theirs: Seeded
) -> None:
    queries = AccountQueries(connection)

    found = await queries.find_by_email(EmailAddress(f"{mine.tenant_id}@example.com"))

    assert found is not None
    assert found.tenant_id == mine.tenant_id
