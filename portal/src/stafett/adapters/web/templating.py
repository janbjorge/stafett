"""Jinja2 environment for the control plane and the site.

The environment is built once at import of the router and reused for every
request: templates are compiled on first use, cached in memory, and cached
across processes via a bytecode cache so a fresh worker does not recompile.
"""

from __future__ import annotations

import hashlib
import tempfile
from collections.abc import Callable, Mapping
from pathlib import Path

from jinja2 import (
    Environment,
    FileSystemBytecodeCache,
    FileSystemLoader,
    select_autoescape,
)
from pydantic import ValidationError

from stafett.config import Settings, get_settings

TEMPLATES = Path(__file__).parent / "templates"
STATIC = Path(__file__).parent / "static"


def _digests(root: Path) -> Mapping[str, str]:
    """Map each static file to a short digest of its contents.

    ``ImmutableStaticFiles`` tells browsers to keep an asset for a year without
    revalidating, so the URL has to change whenever the bytes do. The package
    version cannot carry that: it is bumped by hand and sits still across
    deploys, which would leave an edited stylesheet frozen in every browser that
    had already loaded it. A content digest changes exactly when the file does,
    and only then.

    Built at import, so no request pays for the hashing and no request blocks the
    event loop reading files. The assets cannot change under a running container.
    """
    if not root.is_dir():
        return {}
    return {
        file.relative_to(root).as_posix(): hashlib.sha256(
            file.read_bytes()
        ).hexdigest()[:12]
        for file in sorted(root.rglob("*"))
        if file.is_file()
    }


ASSET_DIGESTS = _digests(STATIC)


def asset_url(path: str) -> str:
    digest = ASSET_DIGESTS.get(path)
    return f"/static/{path}?v={digest}" if digest else f"/static/{path}"


def _origin(pick: Callable[[Settings], str | None]) -> Callable[[str], str]:
    """Build a template helper that prefixes a path with a configured origin.

    Resolved per call rather than at import: ``get_settings`` is cached, but a
    template is compiled once and reused by every process, and settings may not
    validate at all when the environment is empty. An unset origin falls back to
    the bare path, which is what a single-origin development stack wants and
    what keeps unconfigured tests working.
    """

    def build(path: str = "/") -> str:
        try:
            base = pick(get_settings())
        except ValidationError:
            base = None
        return f"{base}{path}" if base else path

    return build


site_url = _origin(lambda settings: settings.site_origin)
app_url = _origin(lambda settings: settings.app_base_url)
api_url = _origin(lambda settings: settings.api_origin)


def build_environment(*, auto_reload: bool = False) -> Environment:
    environment = Environment(
        loader=FileSystemLoader(TEMPLATES),
        autoescape=select_autoescape(("html", "xml")),
        bytecode_cache=FileSystemBytecodeCache(
            tempfile.mkdtemp(prefix="stafett-jinja-")
        ),
        auto_reload=auto_reload,
        trim_blocks=True,
        lstrip_blocks=True,
        enable_async=True,
    )
    # Cross-origin links: the site, the control plane, and the API each answer
    # on their own host (ADR 0008), so a template that points at another one
    # cannot use a root-relative path.
    environment.globals.update(
        site_url=site_url,
        app_url=app_url,
        api_url=api_url,
    )
    return environment
