"""Public marketing pages, docs, and the API explorer."""

from __future__ import annotations

from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, Response
from markdown_it import MarkdownIt

from stafett.adapters.web import docs as docs_source
from stafett.adapters.web.routes._shared import (
    _render,
    _render_text,
    api_docs_router,
    public_router,
    robots,
)

_markdown = MarkdownIt("commonmark", {"html": False, "linkify": True}).enable("table")


@public_router.get("/")
async def landing(request: Request) -> HTMLResponse:
    return await _render(request, "landing.html", with_csrf=False)


@public_router.get("/about")
async def about(request: Request) -> HTMLResponse:
    return await _render(request, "about.html", with_csrf=False)


@public_router.get("/pricing")
async def pricing(request: Request) -> HTMLResponse:
    return await _render(request, "pricing.html", with_csrf=False)


@public_router.get("/abuse")
async def abuse(request: Request) -> HTMLResponse:
    """Where the delivery User-Agent points (ADR 0034).

    A destination operator reaching this page is not a customer and may be
    having a bad day, so it stays reachable without a session and says what to
    send us and how to stop the traffic themselves.
    """
    return await _render(request, "abuse.html", with_csrf=False)


@public_router.get("/terms")
async def terms(request: Request) -> HTMLResponse:
    return await _render(request, "terms.html", with_csrf=False)


@public_router.get("/privacy")
async def privacy(request: Request) -> HTMLResponse:
    return await _render(request, "privacy.html", with_csrf=False)


@public_router.get("/llms.txt")
async def llms_txt() -> PlainTextResponse:
    """Index for agents reading the site, per the llmstxt.org convention.

    Deliberately small: an H1, a one-line summary, and link lists, so an agent
    can afford to read the whole thing before deciding what to fetch. The
    `## Optional` section is the part it can skip under context pressure.
    """
    return await _render_text("llms.txt")


@public_router.get("/robots.txt")
async def robots_txt() -> PlainTextResponse:
    """The site is the one origin meant to be indexed."""
    return robots(allow=True)


@public_router.get("/docs")
async def docs_index(request: Request) -> Response:
    pages = docs_source.available()
    if not pages:
        raise HTTPException(status_code=404, detail="documentation is not bundled")
    return await _docs_page(request, pages[0].slug)


@public_router.get("/docs/{slug}")
async def docs_page(request: Request, slug: str) -> Response:
    return await _docs_page(request, slug)


@api_docs_router.get("/api-docs")
async def api_docs(request: Request) -> HTMLResponse:
    """Serve the OpenAPI explorer with vendored assets.

    Registered here rather than left to FastAPI so the page can reference the
    Swagger bundle on our own origin and keep its boot call out of the markup.
    It rides with the API origin, because the bundle fetches ``/openapi.json``
    relative to itself and only that origin serves the schema (ADR 0047).
    """
    return await _render(request, "api_docs.html", with_csrf=False)


@api_docs_router.get("/robots.txt")
async def api_robots_txt() -> PlainTextResponse:
    """Nothing on the API origin is for a crawler.

    Every route but this one and ``/health`` needs a bearer token, and the
    explorer is a rendering of the schema the site already documents in prose.
    """
    return robots(allow=False)


async def _docs_page(request: Request, slug: str) -> Response:
    pages = docs_source.available()
    page = next((item for item in pages if item.slug == slug), None)
    if page is None:
        raise HTTPException(status_code=404, detail="documentation page not found")

    content = _markdown.render(docs_source.read(page))
    return await _render(
        request,
        "docs.html",
        # Like every other public page: minting a token would write to a session
        # this app does not have, and the page has no form to protect.
        with_csrf=False,
        page_title=page.title,
        content=content,
    )
