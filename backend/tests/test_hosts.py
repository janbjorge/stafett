"""Host-based dispatch for the web service (ADR 0008).

One process answers both stafett.dev and app.stafett.dev, so something has to
decide which app a request belongs to. That decision is the only place a Host
header changes behaviour, which is why its edges are pinned here.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from stafett.adapters.web.hosts import HostRouter, normalize_host
from stafett.app import create_control_app, create_site_app, create_web_app
from stafett.config import get_settings

SITE_ORIGIN = "https://stafett.test"
APP_ORIGIN = "https://app.stafett.test"
API_ORIGIN = "https://api.stafett.test"


@pytest.fixture(autouse=True)
def _origins(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv(
        "STAFETT_DATABASE_URL", "postgresql://u:p@localhost:5432/stafett"
    )
    monkeypatch.setenv("STAFETT_SIGNING_SECRET", "whsec_test")
    monkeypatch.setenv("STAFETT_SITE_BASE_URL", SITE_ORIGIN)
    monkeypatch.setenv("STAFETT_APP_BASE_URL", APP_ORIGIN)
    monkeypatch.setenv("STAFETT_API_BASE_URL", API_ORIGIN)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _named(name: str) -> FastAPI:
    """A minimal app that answers with its own name, so routing is observable."""
    app = FastAPI()
    app.get("/")(lambda: name)
    return app


def _router(**kwargs: object) -> HostRouter:
    site, control = _named("site"), _named("control")
    return HostRouter(
        routes={"stafett.test": site, "app.stafett.test": control, **kwargs},  # type: ignore[dict-item]
        default=site,
        primary=control,
    )


def _who(router: HostRouter, host: str) -> str:
    client = TestClient(router)
    name = client.get("/", headers={"host": host}).json()
    assert isinstance(name, str)
    return name


def test_each_host_reaches_its_own_app() -> None:
    router = _router()
    assert _who(router, "stafett.test") == "site"
    assert _who(router, "app.stafett.test") == "control"


def test_the_port_is_not_part_of_the_match() -> None:
    """Fly terminates TLS on 443 and forwards, but a laptop uses a port."""
    assert _who(_router(), "app.stafett.test:8000") == "control"


def test_matching_is_case_insensitive() -> None:
    """Host is case-insensitive by RFC, and a client may send any casing."""
    assert _who(_router(), "App.Stafett.Test") == "control"


def test_an_unknown_host_falls_through_to_the_public_site() -> None:
    """A Fly health probe and the *.fly.dev name both arrive this way.

    Serving the marketing page beats an error for a misdirected visitor, and
    nothing behind a session is reachable without naming its host.
    """
    assert _who(_router(), "stafett.fly.dev") == "site"
    assert _who(_router(), "127.0.0.1") == "site"


def test_a_request_with_no_host_header_falls_through_too() -> None:
    router = _router()
    scope_client = TestClient(router)
    # httpx always sends Host, so the header is stripped at the transport edge.
    response = scope_client.request("GET", "/", headers={"host": ""})
    assert response.json() == "site"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Stafett.Test", "stafett.test"),
        ("stafett.test:8000", "stafett.test"),
        (" stafett.test ", "stafett.test"),
        ("[::1]:8000", "[::1]"),
        ("[::1]", "[::1]"),
    ],
)
def test_normalize_host(raw: str, expected: str) -> None:
    assert normalize_host(raw) == expected


def test_lifespan_reaches_the_control_plane_and_nothing_else() -> None:
    """One child owns startup state; the rest register none.

    Multiplexing the lifespan protocol across every child would buy nothing and
    add a second way for boot to fail.
    """
    entered: list[str] = []

    def instrumented(name: str) -> FastAPI:
        @asynccontextmanager
        async def lifespan(app: FastAPI) -> AsyncIterator[None]:
            entered.append(name)
            yield

        app = FastAPI(lifespan=lifespan)
        app.get("/")(lambda: name)
        return app

    site, control = instrumented("site"), instrumented("control")
    router = HostRouter(
        routes={"stafett.test": site, "app.stafett.test": control},
        default=site,
        primary=control,
    )

    with TestClient(router):
        pass

    assert entered == ["control"]


def test_the_web_app_maps_each_configured_origin() -> None:
    control, site = create_control_app(), create_site_app()
    router = create_web_app(control=control, site=site)

    assert router.routes["app.stafett.test"] is control
    assert router.routes["stafett.test"] is site
    assert router.primary is control
    assert router.default is site
    # The API is its own service unless the preview passes one in.
    assert "api.stafett.test" not in router.routes


def test_the_api_origin_is_mapped_only_when_a_preview_passes_one_in() -> None:
    control, site = create_control_app(), create_site_app()
    api = _named("api")
    router = create_web_app(control=control, site=site, api=api)

    assert router.routes["api.stafett.test"] is api


def test_the_control_plane_wins_a_host_collision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unset site and API origins both fall back to the control plane's.

    A single-origin deployment must still reach the dashboard, so the fallback
    cannot let the site quietly take the host over.
    """
    monkeypatch.delenv("STAFETT_SITE_BASE_URL")
    monkeypatch.delenv("STAFETT_API_BASE_URL")
    get_settings.cache_clear()

    control, site = create_control_app(), create_site_app()
    router = create_web_app(control=control, site=site)

    assert router.routes["app.stafett.test"] is control
    assert len(router.routes) == 1
