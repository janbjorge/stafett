"""Nothing crosses between accounts (ADR 0033, ADR 0037).

Soft tenancy means the boundary is a `tenant_id` predicate and a session claim
rather than a separate database, so the boundary is only as good as its worst
handler. These tests are the adversarial half: two real accounts on one queue,
one account store, one schedule repository, and one billing store, where the
second tenant tries to reach the first tenant's data by id.

Every id used here is a *real* id belonging to the other tenant, obtained the
way an attacker would obtain it — by having it. Guessing is not the threat
model; enforcement is.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import AsyncIterator, Iterator
from typing import cast
from urllib.parse import unquote_plus

import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

from stafett.adapters.events import JobChanged, JobEventBroker
from stafett.adapters.queue import InMemoryBackend
from stafett.adapters.web.deps import ControlPlane
from stafett.adapters.web.routes import job_event_stream
from stafett.adapters.web.security import SESSION_TENANT_KEY
from stafett.app import create_app
from stafett.domain.jobs.models import (
    DEFAULT_TENANT_ID,
    Job,
    TenantId,
    new_job_id,
    new_tenant_id,
)
from tests.dashboard import (
    SESSION_SECRET,
    TwoTenants,
    create_schedule,
    csrf_from,
    enqueue,
    log_in_with_password,
    login_settings,
    seed_dead_job,
    two_tenants,
)
from tests.dashboard import client as dashboard_client

FIRST_URL = "https://api.acme.dev/webhooks/first"
SECOND_URL = "https://api.northwind.app/webhooks/second"

# What the dashboard actually renders: the ``endpoint`` filter drops the scheme
# (templating.endpoint), so a page assertion has to match the rendered form.
FIRST_ENDPOINT = "api.acme.dev/webhooks/first"
SECOND_ENDPOINT = "api.northwind.app/webhooks/second"


@pytest.fixture(autouse=True)
def _settings(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    yield from login_settings(monkeypatch)


@pytest.fixture
def tenants() -> TwoTenants:
    return two_tenants()


def _attempts_metric(page: str) -> str:
    """The "Delivery attempts" figure from the billing page."""
    match = re.search(
        r'Delivery attempts</div>\s*<div class="metric-value">([^<]+)', page
    )
    assert match is not None, "the billing page did not render an attempts metric"
    return match.group(1).strip()


def _token_id(session: TestClient) -> str:
    page = session.get("/app/tokens").text
    match = re.search(r"/app/tokens/([0-9a-f-]{36})/revoke", page)
    assert match is not None, "no token id rendered"
    return match.group(1)


# --------------------------------------------------------------- job reads


def test_a_job_id_from_another_tenant_is_not_readable(tenants: TwoTenants) -> None:
    job_id = enqueue(tenants.first.session, tenants.first.token, FIRST_URL)

    response = tenants.second.session.get(f"/app/jobs/{job_id}")

    assert response.status_code == 404
    assert FIRST_ENDPOINT not in response.text


def test_a_job_id_from_another_tenant_is_not_readable_as_a_fragment(
    tenants: TwoTenants,
) -> None:
    """The fragment endpoint is a separate handler and a separate chance to leak."""
    job_id = enqueue(tenants.first.session, tenants.first.token, FIRST_URL)

    response = tenants.second.session.get(f"/app/jobs/{job_id}/fragment")

    assert response.status_code == 404
    assert FIRST_ENDPOINT not in response.text


def test_the_owner_can_still_read_its_own_job(tenants: TwoTenants) -> None:
    """The counter-test: 404 for everyone would also pass the test above."""
    job_id = enqueue(tenants.first.session, tenants.first.token, FIRST_URL)

    response = tenants.first.session.get(f"/app/jobs/{job_id}")

    assert response.status_code == 200
    assert FIRST_ENDPOINT in response.text


def test_the_ledger_shows_only_this_tenants_jobs(tenants: TwoTenants) -> None:
    enqueue(tenants.first.session, tenants.first.token, FIRST_URL)
    enqueue(tenants.second.session, tenants.second.token, SECOND_URL)

    first = tenants.first.session.get("/app/jobs").text
    second = tenants.second.session.get("/app/jobs").text

    assert FIRST_ENDPOINT in first and SECOND_ENDPOINT not in first
    assert SECOND_ENDPOINT in second and FIRST_ENDPOINT not in second


def test_the_ledger_search_cannot_reach_another_tenants_job(
    tenants: TwoTenants,
) -> None:
    """A search box is a query the caller controls; it must stay inside the tenant."""
    enqueue(tenants.first.session, tenants.first.token, FIRST_URL)

    response = tenants.second.session.get("/app/jobs", params={"q": "acme.dev"})

    assert response.status_code == 200
    assert FIRST_ENDPOINT not in response.text


def test_searching_by_another_tenants_job_id_finds_nothing(
    tenants: TwoTenants,
) -> None:
    job_id = enqueue(tenants.first.session, tenants.first.token, FIRST_URL)

    response = tenants.second.session.get("/app/jobs", params={"q": job_id})

    assert response.status_code == 200
    # The id itself comes back in the search box, which is fine — it is the
    # caller's own input. What must not come back is a row for it.
    assert FIRST_ENDPOINT not in response.text
    assert f"/app/jobs/{job_id}" not in response.text


def test_the_ledger_fragment_is_scoped_too(tenants: TwoTenants) -> None:
    enqueue(tenants.first.session, tenants.first.token, FIRST_URL)

    response = tenants.second.session.get("/app/jobs/fragment")

    assert response.status_code == 200
    assert FIRST_ENDPOINT not in response.text


def test_the_status_chips_count_only_this_tenants_jobs(tenants: TwoTenants) -> None:
    for _ in range(3):
        enqueue(tenants.first.session, tenants.first.token, FIRST_URL)

    theirs = tenants.first.session.get("/app/jobs").text
    mine = tenants.second.session.get("/app/jobs").text

    # jobs.html renders each chip as "LABEL · count".
    assert "ALL · 3" in theirs
    assert "ALL · 0" in mine


def test_the_overview_shows_only_this_tenants_recent_jobs(
    tenants: TwoTenants,
) -> None:
    enqueue(tenants.first.session, tenants.first.token, FIRST_URL)

    assert FIRST_ENDPOINT not in tenants.second.session.get("/app").text
    assert FIRST_ENDPOINT not in tenants.second.session.get("/app/fragment/recent").text


# --------------------------------------------------------------------- DLQ


def test_the_dlq_lists_only_this_tenants_dead_jobs(tenants: TwoTenants) -> None:
    seed_dead_job(tenants.backend, tenants.first.tenant_id, FIRST_URL)
    seed_dead_job(tenants.backend, tenants.second.tenant_id, SECOND_URL)

    page = tenants.second.session.get("/app/dlq").text

    assert SECOND_ENDPOINT in page
    assert FIRST_ENDPOINT not in page


def test_replaying_another_tenants_job_is_refused(tenants: TwoTenants) -> None:
    job_id = seed_dead_job(tenants.backend, tenants.first.tenant_id, FIRST_URL)
    session = tenants.second.session
    csrf = csrf_from(session.get("/app/dlq").text)

    response = session.post(f"/app/jobs/{job_id}/replay", data={"csrf": csrf})

    assert response.status_code == 404
    # Still dead, still the first tenant's.
    assert FIRST_ENDPOINT in tenants.first.session.get("/app/dlq").text


def test_bulk_replay_skips_another_tenants_job_ids(tenants: TwoTenants) -> None:
    foreign = seed_dead_job(tenants.backend, tenants.first.tenant_id, FIRST_URL)
    session = tenants.second.session
    csrf = csrf_from(session.get("/app/dlq").text)

    response = session.post(
        "/app/dlq/replay", data={"csrf": csrf, "job_id": [str(foreign)]}
    )

    assert response.status_code == 303
    summary = unquote_plus(response.headers["location"])
    assert "Replayed 0 job(s)." in summary
    # Still dead-lettered for its owner: nothing was requeued.
    assert FIRST_ENDPOINT in tenants.first.session.get("/app/dlq").text


# ------------------------------------------------------------------ tokens


def test_another_tenants_token_is_not_listed(tenants: TwoTenants) -> None:
    page = tenants.second.session.get("/app/tokens").text

    assert tenants.first.token[:12] not in page


def test_revoking_another_tenants_token_leaves_it_working(
    tenants: TwoTenants,
) -> None:
    """The revoke handler takes an id from the URL — the classic IDOR shape."""
    victim_token_id = _token_id(tenants.first.session)
    session = tenants.second.session
    csrf = csrf_from(session.get("/app/tokens").text)

    session.post(f"/app/tokens/{victim_token_id}/revoke", data={"csrf": csrf})

    # The credential still authenticates: nothing was revoked.
    enqueue(tenants.first.session, tenants.first.token, FIRST_URL)


def test_a_tenant_can_revoke_its_own_token(tenants: TwoTenants) -> None:
    """Counter-test: revoke has to actually work, or the test above proves nothing."""
    session = tenants.first.session
    token_id = _token_id(session)
    csrf = csrf_from(session.get("/app/tokens").text)

    session.post(f"/app/tokens/{token_id}/revoke", data={"csrf": csrf})

    response = session.post(
        "/enqueue",
        json={"url": FIRST_URL},
        headers={"authorization": f"Bearer {tenants.first.token}"},
    )
    assert response.status_code == 401


# --------------------------------------------------------------- schedules


def test_another_tenants_schedule_is_not_listed(tenants: TwoTenants) -> None:
    schedule_id = create_schedule(tenants.first.session, "first-nightly", FIRST_URL)

    page = tenants.second.session.get("/app/schedules").text

    # The table renders the name and the id, not the URL (schedules.html).
    assert "first-nightly" not in page
    assert schedule_id not in page


def test_deleting_another_tenants_schedule_leaves_it_in_place(
    tenants: TwoTenants,
) -> None:
    schedule_id = create_schedule(tenants.first.session, "first-nightly", FIRST_URL)
    session = tenants.second.session
    csrf = csrf_from(session.get("/app/schedules").text)

    session.post(f"/app/schedules/{schedule_id}/delete", data={"csrf": csrf})

    owner_page = tenants.first.session.get("/app/schedules").text
    assert schedule_id in owner_page
    assert "first-nightly" in owner_page


def test_a_tenant_can_delete_its_own_schedule(tenants: TwoTenants) -> None:
    session = tenants.first.session
    schedule_id = create_schedule(session, "first-nightly", FIRST_URL)
    csrf = csrf_from(session.get("/app/schedules").text)

    session.post(f"/app/schedules/{schedule_id}/delete", data={"csrf": csrf})

    assert schedule_id not in session.get("/app/schedules").text


# ----------------------------------------------------------------- billing


def test_the_billing_page_reports_only_this_tenants_usage(
    tenants: TwoTenants,
) -> None:
    """Metered usage is money; reading someone else's is a disclosure, not a bug."""
    for _ in range(7):
        asyncio.run(
            tenants.billing.record_attempt(
                tenants.first.tenant_id, delivered_bytes=1_000
            )
        )

    own = tenants.second.session.get("/app/profile")
    theirs = tenants.first.session.get("/app/profile")

    assert own.status_code == 200 and theirs.status_code == 200
    # The owner sees the seven attempts, so a zero for the other tenant is
    # isolation rather than a page that renders nothing at all.
    assert _attempts_metric(theirs.text) == "7"
    assert _attempts_metric(own.text) == "0"


# --------------------------------------------------------------- public API


def test_a_bearer_token_cannot_read_another_tenants_job(tenants: TwoTenants) -> None:
    job_id = enqueue(tenants.first.session, tenants.first.token, FIRST_URL)

    response = tenants.second.session.get(
        f"/jobs/{job_id}",
        headers={"authorization": f"Bearer {tenants.second.token}"},
    )

    assert response.status_code == 404
    assert FIRST_ENDPOINT not in response.text


def test_a_bearer_token_cannot_cancel_another_tenants_job(
    tenants: TwoTenants,
) -> None:
    job_id = enqueue(tenants.first.session, tenants.first.token, FIRST_URL)

    response = tenants.second.session.delete(
        f"/jobs/{job_id}",
        headers={"authorization": f"Bearer {tenants.second.token}"},
    )

    assert response.status_code == 404
    owner = tenants.first.session.get(
        f"/jobs/{job_id}", headers={"authorization": f"Bearer {tenants.first.token}"}
    )
    assert owner.status_code == 200
    assert owner.json()["status"] == "queued"


def test_the_owner_can_read_its_own_job_over_the_api(tenants: TwoTenants) -> None:
    job_id = enqueue(tenants.first.session, tenants.first.token, FIRST_URL)

    response = tenants.first.session.get(
        f"/jobs/{job_id}", headers={"authorization": f"Bearer {tenants.first.token}"}
    )

    assert response.status_code == 200
    assert response.json()["id"] == job_id


# ------------------------------------------------- the session owns the tenant


def test_a_tenant_id_query_parameter_is_ignored(tenants: TwoTenants) -> None:
    enqueue(tenants.first.session, tenants.first.token, FIRST_URL)

    response = tenants.second.session.get(
        "/app/jobs", params={"tenant_id": tenants.first.tenant_id}
    )

    assert response.status_code == 200
    assert FIRST_ENDPOINT not in response.text


def test_a_tenant_header_is_ignored(tenants: TwoTenants) -> None:
    enqueue(tenants.first.session, tenants.first.token, FIRST_URL)

    response = tenants.second.session.get(
        "/app/jobs",
        headers={
            "stafett-tenant": tenants.first.tenant_id,
            "x-tenant-id": tenants.first.tenant_id,
        },
    )

    assert response.status_code == 200
    assert FIRST_ENDPOINT not in response.text


def test_a_tenant_id_form_field_is_ignored(tenants: TwoTenants) -> None:
    foreign = seed_dead_job(tenants.backend, tenants.first.tenant_id, FIRST_URL)
    session = tenants.second.session
    csrf = csrf_from(session.get("/app/dlq").text)

    response = session.post(
        "/app/dlq/replay",
        data={
            "csrf": csrf,
            "job_id": [str(foreign)],
            "tenant_id": tenants.first.tenant_id,
        },
    )

    assert response.status_code == 303
    assert FIRST_ENDPOINT in tenants.first.session.get("/app/dlq").text


def test_a_staff_session_sees_the_default_tenant_only(tenants: TwoTenants) -> None:
    """The operator password grants staff access, not access to an account."""
    enqueue(tenants.first.session, tenants.first.token, FIRST_URL)
    staff = log_in_with_password(dashboard_client(queue=tenants.backend))

    page = staff.get("/app/jobs").text

    assert FIRST_ENDPOINT not in page
    assert DEFAULT_TENANT_ID != tenants.first.tenant_id


# ------------------------------------------------------------- live updates


class _SessionRequest:
    """The parts of a request the SSE stream consults: session and disconnect."""

    def __init__(self, tenant_id: TenantId | None) -> None:
        self.disconnected = False
        self.session: dict[str, str] = {}
        if tenant_id is not None:
            self.session[SESSION_TENANT_KEY] = str(tenant_id)

    async def is_disconnected(self) -> bool:
        return self.disconnected


async def _stream_for(
    backend: InMemoryBackend, tenant_id: TenantId, broker: JobEventBroker
) -> AsyncIterator[dict[str, str]]:
    app = create_app(queue=backend, broker=broker, session_secret=SESSION_SECRET)
    plane = app.state.control_plane
    assert isinstance(plane, ControlPlane)
    return job_event_stream(cast(Request, _SessionRequest(tenant_id)), plane)


def _queued_metric(markup: str) -> str:
    match = re.search(r'<div class="metric-value">([^<]+)</div>', markup)
    assert match is not None, "no queued metric in the pushed markup"
    return match.group(1).strip()


async def test_the_sse_opening_frames_carry_only_this_tenants_metrics() -> None:
    """The opening push is rendered server-side, so it can leak counts directly."""
    backend = InMemoryBackend()
    noisy, quiet = new_tenant_id(), new_tenant_id()
    for _ in range(3):
        await backend.enqueue(Job(tenant_id=noisy, url=FIRST_URL))

    noisy_frames = [await anext(await _stream_for(backend, noisy, JobEventBroker()))]
    quiet_frames = [await anext(await _stream_for(backend, quiet, JobEventBroker()))]

    assert _queued_metric(noisy_frames[0]["data"]) == "3"
    assert _queued_metric(quiet_frames[0]["data"]) == "0"


async def test_the_sse_stream_drops_another_tenants_events() -> None:
    backend = InMemoryBackend()
    mine, theirs = new_tenant_id(), new_tenant_id()
    broker = JobEventBroker()
    stream = await _stream_for(backend, mine, broker)
    for _ in range(3):
        await anext(stream)

    broker.publish(JobChanged(tenant_id=theirs, job_id=new_job_id()))

    with pytest.raises(TimeoutError):
        await asyncio.wait_for(anext(stream), timeout=0.5)


async def test_the_sse_stream_still_delivers_this_tenants_events() -> None:
    """Counter-test: a stream that pushes nothing would pass the test above."""
    backend = InMemoryBackend()
    mine = new_tenant_id()
    broker = JobEventBroker()
    stream = await _stream_for(backend, mine, broker)
    for _ in range(3):
        await anext(stream)

    broker.publish(JobChanged(tenant_id=mine, job_id=new_job_id()))

    pushed = [await anext(stream) for _ in range(4)]
    assert [message["event"] for message in pushed] == [
        "metrics",
        "dlq-badge",
        "freshness",
        "jobs-changed",
    ]
