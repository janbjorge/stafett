"""Control-plane and site rendering, auth, and CSRF through the HTTP surface."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from stafett.adapters.web.routes import static
from stafett.adapters.web.templating import STATIC
from stafett.app import (
    Services,
    build_services,
    create_control_app,
    create_site_app,
)
from stafett.config import get_settings

OPERATOR_PASSWORD = "operator-test-password"
SESSION_SECRET = "session-test-secret-with-enough-entropy"

SITE_ORIGIN = "https://stafett.test"
APP_ORIGIN = "https://app.stafett.test"

# The clients' own origin. HTTPS so a Secure cookie is actually stored and sent
# back; over http:// it would be dropped and every authenticated assertion would
# fail for the wrong reason.
CLIENT_ORIGIN = "https://testserver"


@pytest.fixture(autouse=True)
def _control_plane_settings(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv(
        "STAFETT_DATABASE_URL", "postgresql://u:p@localhost:5432/stafett"
    )
    monkeypatch.setenv("STAFETT_OPERATOR_PASSWORD", OPERATOR_PASSWORD)
    monkeypatch.setenv("STAFETT_SESSION_SECRET", SESSION_SECRET)
    monkeypatch.setenv("STAFETT_SITE_BASE_URL", SITE_ORIGIN)
    monkeypatch.setenv("STAFETT_APP_BASE_URL", APP_ORIGIN)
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


def _site() -> TestClient:
    return TestClient(create_site_app(), base_url=CLIENT_ORIGIN, follow_redirects=False)


def _logged_in(services: Services | None = None, **kwargs: object) -> TestClient:
    client = _client(services, **kwargs)
    csrf = _csrf_from(client.get("/login").text)
    response = client.post("/login", data={"password": OPERATOR_PASSWORD, "csrf": csrf})
    assert response.status_code == 303
    return client


def _for(origin: str, **kwargs: object) -> TestClient:
    """The app that answers ``origin``, so a path is asked of its own host."""
    if origin == "site":
        return _site()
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

    for path in ("/", "/about", "/docs", "/docs/api-reference", "/health"):
        assert client.get(path).status_code == 200

    # Everything with a session behind it lives elsewhere.
    for path in ("/enqueue", "/api-docs", "/login", "/profile", "/pricing"):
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
    for path in ("/", "/about", "/docs", "/health"):
        assert "set-cookie" not in client.get(path).headers, path


def test_each_origin_serves_its_own_crawl_policy() -> None:
    """A robots file governs only the host that served it (ADR 0008).

    The site is the surface meant to be indexed. The control plane bounces every
    anonymous caller to a login form, so it has nothing a crawler should keep.
    """
    assert _site().get("/robots.txt").text == "User-agent: *\nAllow: /\n"
    assert _client().get("/robots.txt").text == "User-agent: *\nDisallow: /\n"


def test_the_control_plane_serves_robots_without_a_session() -> None:
    """A crawler has no cookie, so a 303 to /login would tell it nothing."""
    assert _client().get("/robots.txt").status_code == 200


def test_the_preview_serves_both_origins_from_one_process() -> None:
    """The site and the control plane share one in-memory Machine."""
    from stafett.app import create_web_app, memory_control_app

    # Built here rather than imported: the module-level app mapped its hosts
    # from the environment at import time, before this test set it.
    preview = create_web_app(control=memory_control_app, site=create_site_app())
    client = TestClient(preview, follow_redirects=False)

    def get(host: str, path: str) -> int:
        return client.get(path, headers={"host": host}).status_code

    site_host = "stafett.test"
    assert get(site_host, "/") == 200
    assert get(site_host, "/docs") == 200
    assert get(site_host, "/health") == 200

    assert get("app.stafett.test", "/") == 303
    assert get("app.stafett.test", "/login") == 200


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


def test_public_pages_share_the_compact_docs_header() -> None:
    client = _site()
    for path in ("/", "/about", "/docs"):
        body = client.get(path).text
        assert '<header class="site-header">' in body
        assert '<a class="brand" href="/">STAFETT</a>' in body
        assert 'href="/docs/getting-started">Quickstart</a>' in body
        assert 'href="/docs/api-reference">API reference</a>' in body


def test_public_header_leads_with_the_docs() -> None:
    """Order is deliberate: docs, then about, then account access.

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
            "/about",
            f"{APP_ORIGIN}/",
        )
    ]
    assert positions == sorted(positions), nav
    assert 'href="/abuse"' not in nav


def test_docs_index_is_stafett_documentation_not_swagger() -> None:
    response = _site().get("/docs")
    assert response.status_code == 200
    assert "Quickstart" in response.text
    assert "API reference" in response.text
    assert "swagger" not in response.text.lower()


def test_control_plane_sidebar_stays_operator_only() -> None:
    """Docs live on the public site; the control plane keeps the account."""
    shell = _logged_in().get("/").text
    assert ">Profile<" in shell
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
    assert '<a class="brand" href="/">' not in shell


def test_docs_use_the_public_header_not_the_dashboard_shell() -> None:
    docs = _site().get("/docs/api-reference").text
    assert '<header class="site-header">' in docs
    assert 'class="docs-page"' in docs
    assert 'class="sidebar"' not in docs
    assert ">Profile<" not in docs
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
    ["/", "/profile"],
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


# ------------------------------------------------------------------- tokens


def test_csrf_token_rotates_on_login() -> None:
    client = _client()
    anonymous = _csrf_from(client.get("/login").text)
    client.post("/login", data={"password": OPERATOR_PASSWORD, "csrf": anonymous})
    assert _csrf_from(client.get("/").text) != anonymous


# ------------------------------------------------------------------- replay


# ---------------------------------------------------------------------- SSE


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
    assert "script-src 'self';" in policy
    assert "form-action 'self'" in policy
    assert "fonts.googleapis.com" not in policy.split("script-src")[1]


@pytest.mark.parametrize(
    ("origin", "path"),
    [
        ("site", "/"),
        ("site", "/docs"),
        ("app", "/login"),
        ("app", "/"),
    ],
)
def test_no_page_uses_an_inline_style_or_script(origin: str, path: str) -> None:
    """`style-src 'self'` covers style attributes, so an inline one is dead markup.

    Same for inline scripts under `script-src 'self'`.
    """
    markup = _for(origin).get(path).text
    assert 'style="' not in markup
    assert "<style" not in markup
    assert not re.search(r"<script(?![^>]*src=)", markup)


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


def test_pages_are_compressed() -> None:
    client = _logged_in()
    response = client.get("/", headers={"accept-encoding": "gzip"})
    assert response.headers.get("content-encoding") == "gzip"


def test_no_executable_inline_script_is_permitted() -> None:
    policy = _site().get("/").headers["content-security-policy"]
    assert "script-src 'self';" in policy
    assert "unsafe-inline" not in policy
    assert "unsafe-eval" not in policy
