"""Control-plane rendering, auth, CSRF, and replay through the HTTP surface."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from stafett.adapters.events import JobEventBroker
from stafett.adapters.queue import InMemoryBackend
from stafett.adapters.web.routes import static
from stafett.adapters.web.templating import STATIC
from stafett.app import (
    Services,
    build_services,
    create_api_app,
    create_control_app,
    create_site_app,
)
from stafett.config import get_settings
from stafett.domain.jobs import Job, JobStatus
from stafett.domain.jobs.models import DEFAULT_TENANT_ID

OPERATOR_PASSWORD = "operator-test-password"
SESSION_SECRET = "session-test-secret-with-enough-entropy"

SITE_ORIGIN = "https://stafett.test"
APP_ORIGIN = "https://app.stafett.test"
API_ORIGIN = "https://api.stafett.test"

# The clients' own origin. HTTPS so a Secure cookie is actually stored and sent
# back; over http:// it would be dropped and every authenticated assertion would
# fail for the wrong reason.
CLIENT_ORIGIN = "https://testserver"


@pytest.fixture(autouse=True)
def _control_plane_settings(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv(
        "STAFETT_DATABASE_URL", "postgresql://u:p@localhost:5432/stafett"
    )
    monkeypatch.setenv("STAFETT_SIGNING_SECRET", "whsec_test")
    monkeypatch.setenv("STAFETT_OPERATOR_PASSWORD", OPERATOR_PASSWORD)
    monkeypatch.setenv("STAFETT_SESSION_SECRET", SESSION_SECRET)
    monkeypatch.setenv("STAFETT_SITE_BASE_URL", SITE_ORIGIN)
    monkeypatch.setenv("STAFETT_APP_BASE_URL", APP_ORIGIN)
    monkeypatch.setenv("STAFETT_API_BASE_URL", API_ORIGIN)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _client(services: Services | None = None, **kwargs: object) -> TestClient:
    """The control plane, whose routes sit at the root of its origin."""
    return TestClient(
        create_control_app(
            services if services is not None else build_services(**kwargs),  # type: ignore[arg-type]
            session_secret=SESSION_SECRET,
        ),
        base_url=CLIENT_ORIGIN,
        follow_redirects=False,
    )


def _api(services: Services | None = None, **kwargs: object) -> TestClient:
    return TestClient(
        create_api_app(
            services if services is not None else build_services(**kwargs)  # type: ignore[arg-type]
        ),
        base_url=CLIENT_ORIGIN,
        follow_redirects=False,
    )


def _site() -> TestClient:
    return TestClient(create_site_app(), base_url=CLIENT_ORIGIN, follow_redirects=False)


def _logged_in(services: Services | None = None, **kwargs: object) -> TestClient:
    client = _client(services, **kwargs)
    csrf = _csrf_from(client.get("/login").text)
    response = client.post("/login", data={"password": OPERATOR_PASSWORD, "csrf": csrf})
    assert response.status_code == 303
    return client


def _pair(**kwargs: object) -> tuple[TestClient, TestClient]:
    """A logged-in dashboard and an API client over one set of services.

    Two origins (ADR 0008), one queue: what the dashboard shows has to be what
    the API accepted, and a token minted in one has to authenticate the other.
    """
    services = build_services(**kwargs)  # type: ignore[arg-type]
    return _logged_in(services), _api(services)


def _for(origin: str, **kwargs: object) -> TestClient:
    """The app that answers ``origin``, so a path is asked of its own host."""
    if origin == "site":
        return _site()
    if origin == "api":
        return _api(None, **kwargs)
    return _logged_in(None, **kwargs)


def _csrf_from(html: str) -> str:
    match = re.search(r'name="csrf" value="([^"]+)"', html)
    assert match is not None, "no CSRF token rendered"
    return match.group(1)


# ------------------------------------------------------------------- public


def test_landing_renders_without_a_session() -> None:
    response = _site().get("/")
    assert response.status_code == 200
    assert "Give us a job" in response.text
    assert '"url"' in response.text
    # at-least-once delivery has to be stated wherever we describe delivery
    assert "at-least-once" in response.text.lower()
    assert response.headers["content-security-policy"].endswith(
        "frame-ancestors 'none'"
    )


def test_public_site_exposes_only_marketing_docs_and_health() -> None:
    client = _site()

    for path in ("/", "/about", "/pricing", "/docs", "/docs/api-reference", "/health"):
        assert client.get(path).status_code == 200

    # Everything with a session or a bearer token behind it lives elsewhere.
    for path in ("/enqueue", "/api-docs", "/login", "/jobs", "/tokens"):
        assert client.get(path).status_code == 404

    # The header links out to the control plane by absolute URL, because it is
    # a different origin (ADR 0008), and never by a path this app would serve.
    docs = client.get("/docs").text
    header = docs.split('<header class="site-header">', 1)[1].split("</header>", 1)[0]
    assert f'href="{APP_ORIGIN}/"' in header
    assert 'href="/app"' not in header
    assert 'href="/api-docs"' not in header


def test_the_public_site_never_issues_a_cookie() -> None:
    """It carries no session middleware at all, so there is nothing to set."""
    client = _site()
    for path in ("/", "/about", "/pricing", "/docs", "/health"):
        assert "set-cookie" not in client.get(path).headers, path


def test_each_origin_serves_its_own_crawl_policy() -> None:
    """A robots file governs only the host that served it (ADR 0008).

    The site is the surface meant to be indexed. The control plane bounces every
    anonymous caller to a login form, and the API answers nothing useful without
    a bearer token, so neither has anything a crawler should keep.
    """
    assert _site().get("/robots.txt").text == "User-agent: *\nAllow: /\n"
    assert _client().get("/robots.txt").text == "User-agent: *\nDisallow: /\n"
    assert _api().get("/robots.txt").text == "User-agent: *\nDisallow: /\n"


def test_the_control_plane_serves_robots_without_a_session() -> None:
    """A crawler has no cookie, so a 303 to /login would tell it nothing."""
    assert _client().get("/robots.txt").status_code == 200


def test_the_preview_serves_every_origin_from_one_process() -> None:
    """All three hosts land on one Machine until Postgres exists.

    Two Machines could not share in-process state, so a token minted in the
    dashboard would not authenticate against a separate API.
    """
    from stafett.app import create_web_app, memory_api_app, memory_control_app

    preview = create_web_app(
        control=memory_control_app,
        site=create_site_app(),
        api=memory_api_app,
    )
    client = TestClient(preview, follow_redirects=False)

    def get(host: str, path: str) -> int:
        return client.get(path, headers={"host": host}).status_code

    site_host = "stafett.test"
    assert get(site_host, "/") == 200
    assert get(site_host, "/docs") == 200
    assert get(site_host, "/health") == 200

    assert get("app.stafett.test", "/") == 303
    assert get("app.stafett.test", "/login") == 200

    assert get("api.stafett.test", "/api-docs") == 200
    assert (
        client.post(
            "/enqueue",
            json={"url": "https://example.com/hook"},
            headers={"host": "api.stafett.test"},
        ).status_code
        == 401
    )


def test_landing_explains_the_delivery_contract() -> None:
    """The landing page has to answer more than "what is this"."""
    body = _site().get("/").text.lower()
    for topic in (
        "backoff",
        "dead-letter queue",
        "standard webhooks",
        "webhook-signature",
        "queue.delay_seconds",
        "when not to use",
    ):
        assert topic in body, f"landing page no longer covers {topic}"


def test_landing_points_customers_at_the_hosted_relay() -> None:
    body = _site().get("/").text.lower()
    assert "https://api.stafett.dev/enqueue" in body
    assert "you enqueue with us" in body
    assert "https://your-stafett" not in body
    assert "self-host" not in body


def test_landing_does_not_lead_with_the_storage_engine() -> None:
    """Which database backs the queue is our problem, not the reader's."""
    assert "postgres" not in _site().get("/").text.lower()


def test_about_renders_without_a_session() -> None:
    response = _site().get("/about")
    assert response.status_code == 200
    body = response.text.lower()
    # The page exists to explain the name and where the project comes from.
    assert "relay" in body
    assert "pgqueuer" in body
    # at-least-once delivery has to be stated wherever we describe delivery
    assert "at-least-once" in body


def test_pricing_renders_on_the_public_site() -> None:
    for client in (_site(),):
        response = client.get("/pricing")
        assert response.status_code == 200
        body = response.text
        assert "$8 per million" in body
        assert "50,000" in body
        # the free tier's hard cap is part of the offer, not fine print
        assert "429" in body
        # at-least-once delivery has to be stated wherever we describe delivery
        assert "at-least-once" in body.lower()
        # planned pricing, not live: the preview stays free until billing exists
        assert "free while we finish billing" in body
        # jb: the page talks about us only, never about competitors
        for competitor in ("qstash", "upstash", "hookdeck", "svix", "cloud tasks"):
            assert competitor not in body.lower()


def test_public_pages_share_the_compact_docs_header() -> None:
    pages = [(_site(), path) for path in ("/", "/about", "/pricing", "/docs")]
    pages.append((_api(), "/api-docs"))
    for client, path in pages:
        body = client.get(path).text
        assert '<header class="site-header">' in body
        assert '<a class="brand" href="/">STAFETT</a>' in body
        assert 'href="/docs/getting-started">Quickstart</a>' in body
        assert 'href="/docs/api-reference">API reference</a>' in body


def test_public_header_leads_with_the_docs() -> None:
    """Order is deliberate: docs, then commercial pages, then account access.

    Duty pages (abuse/terms/privacy) live in the footer, not this nav — see
    public_footer.html.
    """
    body = _site().get("/").text
    nav = body.split('<nav class="site-nav"', 1)[1].split("</nav>", 1)[0]
    positions = [
        nav.index(f'href="{href}"')
        for href in (
            "/docs/getting-started",
            "/docs/api-reference",
            "/pricing",
            "/about",
            f"{APP_ORIGIN}/",
        )
    ]
    assert positions == sorted(positions), nav

    # The explorer is reached from the docs pages, not from the header.
    assert 'href="/api-docs"' not in nav
    assert 'href="/abuse"' not in nav


def test_docs_index_is_stafett_documentation_not_swagger() -> None:
    response = _site().get("/docs")
    assert response.status_code == 200
    assert "Quickstart" in response.text
    assert "API reference" in response.text
    assert "OpenAPI explorer" in response.text
    assert "swagger" not in response.text.lower()

    # The schema and its explorer stay reachable, on the API origin.
    api = _api()
    assert api.get("/openapi.json").status_code == 200
    assert api.get("/api-docs").status_code == 200


def test_openapi_explorer_is_served_without_a_cdn_or_inline_script() -> None:
    """FastAPI's own Swagger page violates the CSP, so we serve our own."""
    client = _api()
    page = client.get("/api-docs")
    assert page.status_code == 200

    assert 'id="swagger-ui"' in page.text
    assert "/static/vendor/swagger-ui-bundle.js" in page.text
    assert "/static/vendor/swagger-ui.css" in page.text
    assert "/static/api-docs.js" in page.text
    assert '<header class="site-header">' in page.text
    # Nothing off-origin, and no inline boot call.
    assert "cdn.jsdelivr.net" not in page.text
    assert "fastapi.tiangolo.com" not in page.text
    assert "SwaggerUIBundle(" not in page.text

    # The assets themselves have to exist on our origin.
    for asset in (
        "/static/vendor/swagger-ui-bundle.js",
        "/static/vendor/swagger-ui.css",
        "/static/api-docs.js",
    ):
        assert client.get(asset).status_code == 200

    # And the spec the explorer loads.
    assert client.get("/openapi.json").status_code == 200


def test_control_plane_sidebar_stays_operator_only() -> None:
    """Docs live on the public site; the dashboard keeps queue operations."""
    shell = _logged_in().get("/").text
    for navitem in ("Overview", "Jobs", "Tokens"):
        assert f">{navitem}<" in shell
    assert ">Quickstart<" not in shell
    assert ">API reference<" not in shell
    assert ">OpenAPI explorer<" not in shell
    assert 'class="navlabel">Docs<' not in shell


def test_control_plane_wordmark_leads_back_to_the_public_site() -> None:
    """The dashboard is not a dead end: the brand leaves for `stafett.dev`.

    Cross-origin, so absolute (ADR 0008), and unboosted, so htmx does not try
    to fetch and swap another origin's page.
    """
    shell = _logged_in().get("/").text
    assert f'<a class="brand" href="{SITE_ORIGIN}/" hx-boost="false">' in shell

    # Overview keeps the dashboard root; the brand no longer duplicates it.
    assert '<a class="brand" href="/">' not in shell
    assert 'href="/">Overview</a>' in shell


def test_docs_use_the_public_header_not_the_dashboard_shell() -> None:
    docs = _site().get("/docs/api-reference").text
    assert '<header class="site-header">' in docs
    assert 'class="docs-page"' in docs
    assert 'class="sidebar"' not in docs
    assert ">Overview<" not in docs
    assert "api.stafett.dev" in docs


def test_docs_page_renders_markdown_as_html() -> None:
    response = _site().get("/docs/api-reference")
    assert response.status_code == 200
    assert "<h1" in response.text
    assert "api.stafett.dev" in response.text


def test_quickstart_is_real_hosted_service_documentation() -> None:
    response = _site().get("/docs/getting-started")
    assert response.status_code == 200
    assert "https://api.stafett.dev/enqueue" in response.text
    assert "at-least-once" in response.text
    assert "has not been written yet" not in response.text


@pytest.mark.parametrize(
    "slug",
    [
        "configuration",
        "deployment",
        "troubleshooting",
        "when-not-to-use",
        "nope",
    ],
)
def test_unpublished_or_unknown_doc_slug_is_404(slug: str) -> None:
    assert _site().get(f"/docs/{slug}").status_code == 404


# --------------------------------------------------------------------- auth


@pytest.mark.parametrize(
    "path",
    ["/", "/jobs", "/dlq", "/tokens", "/events/jobs"],
)
def test_control_plane_requires_operator_login(path: str) -> None:
    response = _client().get(path)
    assert response.status_code == 303
    assert response.headers["location"].startswith("/login?next=")


def test_login_rejects_wrong_password() -> None:
    client = _client()
    csrf = _csrf_from(client.get("/login").text)
    response = client.post("/login", data={"password": "nope", "csrf": csrf})
    assert response.status_code == 200
    assert "Incorrect password" in response.text
    assert client.get("/").status_code == 303


def test_stale_login_token_re_renders_instead_of_dead_ending_in_403() -> None:
    """A cleared cookie or a restart with a new signing key must be recoverable.

    The form in front of the operator can never match, so a 403 would leave them
    stuck on a page that cannot succeed.
    """
    client = _client()
    response = client.post(
        "/login", data={"password": OPERATOR_PASSWORD, "csrf": "stale-token"}
    )

    assert response.status_code == 200
    assert "expired" in response.text
    # And the re-rendered form carries a token that now works.
    retried = client.post(
        "/login",
        data={"password": OPERATOR_PASSWORD, "csrf": _csrf_from(response.text)},
    )
    assert retried.status_code == 303
    assert retried.headers["location"] == "/"


def test_shell_omits_sse_wiring_when_no_listener_backs_it() -> None:
    """Otherwise the browser reconnects to a 501 forever (in-memory dev app)."""
    markup = _logged_in().get("/").text
    assert "sse-connect" not in markup
    # With no feed to refresh them, the tables poll at the short interval.
    assert "every 10s" in markup


def _live() -> TestClient:
    """A logged-in client whose control plane reports a live change feed.

    The in-memory app has no Postgres listener, so without an explicit broker
    the templates always take the no-SSE branch and the live-feed behaviour
    would go untested.
    """
    return _logged_in(broker=JobEventBroker())


@pytest.mark.parametrize("path", ["/", "/jobs", "/dlq", "/fragment/recent"])
def test_live_regions_never_animate_their_swap(path: str) -> None:
    """A row that changed on its own has no user action to animate from.

    htmx implements `transition:true` with `document.startViewTransition`, which
    snapshots the document and forces a layout and paint per swap. The change
    feed coalesces at 200ms, so leaving it on the self-refetching tables buys a
    cross-fade nobody asked for at up to five document transitions a second.
    """
    assert "transition:true" not in _live().get(path).text


@pytest.mark.parametrize(
    ("page", "fragment"),
    [("/", "/fragment/recent"), ("/jobs", "/jobs/fragment"), ("/dlq", "/dlq/fragment")],
)
def test_a_refetched_fragment_keeps_the_live_trigger(page: str, fragment: str) -> None:
    """The fragment rewrites its own hx-trigger, so it must agree with the page.

    A fragment rendered without the feed's state would swap the slow backstop
    back to the 10s poll on the first refresh, which is exactly the redundant
    polling the live feed exists to avoid.
    """
    client = _live()

    for markup in (client.get(page).text, client.get(fragment).text):
        assert "sse:jobs-changed from:body, every 60s" in markup
        assert "every 10s" not in markup


def test_login_next_cannot_become_an_open_redirect() -> None:
    client = _client()
    csrf = _csrf_from(client.get("/login").text)
    response = client.post(
        "/login",
        data={
            "password": OPERATOR_PASSWORD,
            "csrf": csrf,
            "next": "https://evil.example.com/",
        },
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/"


def test_logout_clears_the_session() -> None:
    client = _logged_in()
    csrf = _csrf_from(client.get("/").text)
    assert client.post("/logout", data={"csrf": csrf}).status_code == 303
    assert client.get("/").status_code == 303


# -------------------------------------------------------------------- pages


def test_overview_renders_metrics_and_recent_jobs() -> None:
    backend = InMemoryBackend()
    client, api = _pair(queue=backend)

    api.post("/enqueue", json={"url": "https://api.acme.dev/webhooks/ship"})
    response = client.get("/")

    assert response.status_code == 200
    assert "Control plane" in response.text
    assert 'id="metrics"' in response.text
    assert "api.acme.dev/webhooks/ship" in response.text
    # Authenticated pages must not be cached by a shared proxy or the back button
    assert response.headers["cache-control"] == "no-store"


def test_overview_recent_jobs_is_narrower_than_the_ledger() -> None:
    """The two tables are deliberately different shapes in the design.

    Overview shows five columns and a bare attempt count; the ledger adds
    Created, the attempt budget, and an explicit view column.
    """
    backend = InMemoryBackend()
    client, api = _pair(queue=backend)
    api.post("/enqueue", json={"url": "https://api.acme.dev/hook"})

    overview = client.get("/").text
    recent = overview.split('id="recent-rows"')[1].split("</tbody>")[0]
    assert recent.count("<td") == 5
    assert "view &rarr;" not in recent
    # A bare count, not "0/5" — the budget belongs to the ledger only.
    budget = get_settings().max_delivery_attempts
    assert f"0/{budget}" not in recent
    assert f"/{budget}</td>" not in recent
    # The id itself still has to reach the detail page.
    assert 'class="cell-link" href="/jobs/' in recent

    ledger = client.get("/jobs").text
    rows = ledger.split('id="jobs-rows"')[1].split("</tbody>")[0]
    assert rows.count("<td") == 7
    assert "view &rarr;" in rows


def test_jobs_ledger_filters_by_status_chip() -> None:
    backend = InMemoryBackend()
    client, api = _pair(queue=backend)
    api.post("/enqueue", json={"url": "https://api.acme.dev/hook"})

    listed = client.get("/jobs")
    assert listed.status_code == 200
    assert "api.acme.dev/hook" in listed.text

    # No job is dead, so the dead chip's fragment must come back empty.
    fragment = client.get("/jobs/fragment?status=dead")
    assert fragment.status_code == 200
    assert "api.acme.dev/hook" not in fragment.text
    assert "No jobs match this filter" in fragment.text


def test_jobs_ledger_searches_by_endpoint() -> None:
    client, api = _pair()
    api.post("/enqueue", json={"url": "https://api.acme.dev/hook"})
    api.post("/enqueue", json={"url": "https://other.example/hook"})

    fragment = client.get("/jobs/fragment?q=acme")
    assert "api.acme.dev/hook" in fragment.text
    assert "other.example/hook" not in fragment.text


def test_job_detail_always_states_the_privacy_and_idempotency_contract() -> None:
    client, api = _pair()
    job_id = api.post("/enqueue", json={"url": "https://api.acme.dev/hook"}).json()[
        "id"
    ]

    response = client.get(f"/jobs/{job_id}")
    assert response.status_code == 200
    assert (
        "Payload, callback headers, and signing keys are never stored or displayed."
        in response.text
    )
    assert "Consumers must be idempotent" in response.text
    assert "delivery is typically once" in response.text
    assert "at-least-once" in response.text


def test_job_detail_404s_for_an_unknown_job() -> None:
    client = _logged_in()
    missing = "00000000-0000-4000-8000-000000000000"
    assert client.get(f"/jobs/{missing}").status_code == 404


def test_dlq_lists_dead_jobs_with_a_replay_control() -> None:
    backend = InMemoryBackend()
    client = _logged_in(queue=backend)
    job = _dead_job(backend)

    response = client.get("/dlq")
    assert response.status_code == 200
    assert "Dead-letter queue" in response.text
    assert str(job.id) in response.text
    assert "Replay selected (0)" in response.text


def test_dlq_badge_only_appears_when_something_is_dead() -> None:
    backend = InMemoryBackend()
    client = _logged_in(queue=backend)

    quiet = client.get("/")
    assert '<span id="dlq-badge" class="nav-badge" sse-swap="dlq-badge"' in quiet.text
    assert ">1<" not in quiet.text

    _dead_job(backend)
    assert ">1<" in client.get("/").text


# ------------------------------------------------------------------- tokens


def test_operator_can_create_use_and_revoke_api_token() -> None:
    client, api = _pair(require_api_token=True)

    page = client.get("/tokens")
    created = client.post(
        "/tokens",
        data={"name": "ci-deploy", "csrf": _csrf_from(page.text)},
    )
    assert created.status_code == 200

    secret_match = re.search(r'id="new-secret">(stf_[^<]+)<', created.text)
    assert secret_match is not None, "one-time secret was not revealed"
    secret = secret_match.group(1)

    # The secret authenticates against the API, on its own origin.
    enqueued = api.post(
        "/enqueue",
        json={"url": "https://example.com/hook"},
        headers={"Authorization": f"Bearer {secret}"},
    )
    assert enqueued.status_code == 202

    # Reloading the page must never show the secret again.
    reloaded = client.get("/tokens")
    assert secret not in reloaded.text
    assert "stf_" in reloaded.text  # the masked prefix still shows

    token_id = re.search(r"/tokens/([0-9a-f-]{36})/revoke", reloaded.text)
    assert token_id is not None
    revoked = client.post(
        f"/tokens/{token_id.group(1)}/revoke",
        data={"csrf": _csrf_from(reloaded.text)},
    )
    assert revoked.status_code == 303

    rejected = api.post(
        "/enqueue",
        json={"url": "https://example.com/hook"},
        headers={"Authorization": f"Bearer {secret}"},
    )
    assert rejected.status_code == 401


def test_enqueue_requires_a_bearer_token_when_enforcement_is_on() -> None:
    client = _api(require_api_token=True)
    unauthenticated = client.post("/enqueue", json={"url": "https://example.com/hook"})
    assert unauthenticated.status_code == 401
    assert unauthenticated.headers["www-authenticate"] == "Bearer"


def test_token_name_is_validated() -> None:
    client = _logged_in()
    page = client.get("/tokens")
    response = client.post(
        "/tokens", data={"name": "   ", "csrf": _csrf_from(page.text)}
    )
    assert response.status_code == 200
    assert "1 to 80 characters" in response.text


@pytest.mark.parametrize(
    "path",
    ["/tokens", "/logout"],
)
def test_token_mutation_rejects_missing_csrf(path: str) -> None:
    client = _logged_in()
    response = client.post(path, data={"name": "no-csrf"})
    assert response.status_code == 403


def test_csrf_token_rotates_on_login() -> None:
    client = _client()
    anonymous = _csrf_from(client.get("/login").text)
    client.post("/login", data={"password": OPERATOR_PASSWORD, "csrf": anonymous})
    assert _csrf_from(client.get("/").text) != anonymous


# ------------------------------------------------------------------- replay


def test_operator_can_replay_dead_job() -> None:
    backend = InMemoryBackend()
    client, api = _pair(queue=backend)
    job = _dead_job(backend)

    detail = client.get(f"/jobs/{job.id}")
    assert "Replay job" in detail.text

    replayed = client.post(
        f"/jobs/{job.id}/replay", data={"csrf": _csrf_from(detail.text)}
    )
    assert replayed.status_code == 303

    status = api.get(f"/jobs/{job.id}").json()
    # Not "queued": with attempts behind it the job derives "retrying",
    # matching the stafett_job_state precedence on Postgres.
    assert status["status"] == "retrying"
    # History is preserved: the attempt counter does not reset.
    assert status["attempts"] == 3


def test_replaying_a_live_job_is_a_conflict() -> None:
    client, api = _pair()
    job_id = api.post("/enqueue", json={"url": "https://example.com/hook"}).json()["id"]
    page = client.get("/jobs")

    response = client.post(
        f"/jobs/{job_id}/replay", data={"csrf": _csrf_from(page.text)}
    )
    assert response.status_code == 409


def test_bulk_replay_skips_jobs_that_are_no_longer_dead() -> None:
    backend = InMemoryBackend()
    client, api = _pair(queue=backend)
    dead = _dead_job(backend)
    live_id = api.post("/enqueue", json={"url": "https://example.com/hook"}).json()[
        "id"
    ]

    page = client.get("/dlq")
    response = client.post(
        "/dlq/replay",
        data={
            "csrf": _csrf_from(page.text),
            "job_id": [str(dead.id), live_id],
        },
    )
    assert response.status_code == 303
    assert "Replayed+1" in response.headers["location"]
    assert "1+skipped" in response.headers["location"]


# ---------------------------------------------------------------------- SSE


def test_sse_reports_unavailable_without_a_listener() -> None:
    """The in-memory app has no Postgres to listen to, and says so."""
    client = _logged_in()
    assert client.get("/events/jobs").status_code == 501


# ------------------------------------------------------------ static assets


@pytest.mark.parametrize(
    "path",
    ["/static/site.css", "/static/app.js", "/static/vendor/htmx.min.js"],
)
def test_vendored_assets_are_served_from_our_own_origin(path: str) -> None:
    """No CDN, so the CSP can stay at default-src 'self'."""
    response = _client().get(path)
    assert response.status_code == 200
    assert response.content


def test_google_fonts_is_the_only_third_party_origin() -> None:
    """Inter is fetched; everything executable stays vendored (ADR 0008)."""
    markup = _logged_in().get("/").text
    assert "https://fonts.googleapis.com/css2?family=Inter" in markup
    assert "https://unpkg.com" not in markup
    assert "cdn.jsdelivr.net" not in markup
    assert "esm.sh" not in markup


def test_csp_allows_the_font_origins_and_nothing_else_third_party() -> None:
    policy = _site().get("/").headers["content-security-policy"]
    assert "style-src 'self' https://fonts.googleapis.com" in policy
    assert "font-src 'self' https://fonts.gstatic.com" in policy
    # The font origins must not gain the right to run code or take form posts.
    assert "script-src 'self' 'inline-speculation-rules'" in policy
    assert "form-action 'self'" in policy
    assert "fonts.googleapis.com" not in policy.split("script-src")[1]


@pytest.mark.parametrize(
    ("origin", "path"),
    [
        ("site", "/"),
        ("site", "/docs"),
        ("api", "/api-docs"),
        ("app", "/login"),
        ("app", "/"),
        ("app", "/jobs"),
        ("app", "/dlq"),
        ("app", "/tokens"),
    ],
)
def test_no_page_uses_an_inline_style_or_script(origin: str, path: str) -> None:
    """`style-src 'self'` covers style attributes, so an inline one is dead markup.

    Same for inline scripts under `script-src 'self'`. The one exception is the
    speculation-rules block, which is JSON data rather than executable script.
    """
    backend = InMemoryBackend()
    _dead_job(backend)
    client = _for(origin, queue=backend)

    markup = client.get(path).text
    assert 'style="' not in markup
    assert "<style" not in markup
    assert not re.search(r"<script(?![^>]*(?:src=|type=\"speculationrules\"))", markup)


def test_sparkline_sizes_bars_with_classes_not_inline_heights() -> None:
    client = _logged_in()
    markup = client.get("/").text
    assert "bar bar-h-" in markup


def test_versioned_static_assets_are_cached_immutably() -> None:
    response = _client().get(static("vendor/htmx.min.js"))
    assert response.status_code == 200
    assert response.headers["cache-control"] == "public, max-age=31536000, immutable"


def test_asset_urls_are_content_addressed_not_version_stamped() -> None:
    """A year-long immutable cache is only safe if editing a file moves its URL.

    The package version is bumped by hand and sits still across deploys, so
    stamping it would freeze an edited asset in every browser that already had
    it.
    """
    from stafett import __version__

    css, js = static("site.css"), static("app.js")
    assert f"?v={__version__}" not in css
    assert css.split("?v=")[1] != js.split("?v=")[1]

    # And the digest has to track the bytes actually on disk.
    digest = hashlib.sha256((STATIC / "site.css").read_bytes()).hexdigest()[:12]
    assert css == f"/static/site.css?v={digest}"


def test_htmx_indicator_styles_come_from_the_stylesheet_not_an_injected_block() -> None:
    """htmx inserts a <style> element for these unless configured otherwise.

    `style-src 'self'` blocks that element, and site.css already carries the same
    rules, so the injected copy is redundant as well as refused.
    """
    assert '"includeIndicatorStyles":false' in _logged_in().get("/").text
    assert ".htmx-indicator" in (STATIC / "site.css").read_text()


def test_pages_declare_an_icon_so_the_browser_stops_probing_favicon_ico() -> None:
    client = _site()
    assert 'rel="icon"' in client.get("/").text
    assert client.get(static("favicon.svg")).status_code == 200


@pytest.mark.parametrize(
    ("origin", "path"),
    [
        ("site", "/"),
        ("site", "/docs"),
        ("api", "/api-docs"),
        ("app", "/login"),
        ("app", "/"),
    ],
)
def test_rendered_pages_are_never_cached(origin: str, path: str) -> None:
    """Otherwise a deploy leaves stale HTML pointing at assets that have moved.

    The default lives in the header middleware rather than at each route, so a
    new page cannot forget it.
    """
    client = _for(origin)
    assert client.get(path).headers["cache-control"] == "no-store"


def test_csp_permits_speculation_rules_but_no_executable_inline_script() -> None:
    policy = _site().get("/").headers["content-security-policy"]
    assert "script-src 'self' 'inline-speculation-rules'" in policy
    assert "unsafe-inline" not in policy
    assert "unsafe-eval" not in policy


def test_pages_are_compressed() -> None:
    client = _logged_in()
    response = client.get("/", headers={"accept-encoding": "gzip"})
    assert response.headers.get("content-encoding") == "gzip"


def test_sse_is_never_compressed() -> None:
    """gzip buffers a stream, which would stall live updates entirely."""
    client = _logged_in()
    # 501 here because the in-memory app has no listener, but the middleware
    # decision is made on path before the route runs.
    response = client.get("/events/jobs", headers={"accept-encoding": "gzip"})
    assert "content-encoding" not in response.headers


def _dead_job(backend: InMemoryBackend) -> Job:
    """Store a job that has exhausted its retries."""
    import asyncio

    job = Job(
        tenant_id=DEFAULT_TENANT_ID,
        url="https://cb.northwind.app/sync",
        status=JobStatus.dead,
        attempts=3,
    )
    asyncio.run(backend.enqueue(job))
    return job
