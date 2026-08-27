"""Jinja2 environment and display filters for the control plane.

The environment is built once at import of the router and reused for every
request: templates are compiled on first use, cached in memory, and cached
across processes via a bytecode cache so a fresh worker does not recompile.

Every filter here is presentation-only. None of them accept a job payload,
URL with credentials, or signing key.
"""

from __future__ import annotations

import hashlib
import tempfile
from collections.abc import Callable, Mapping
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlsplit

from jinja2 import (
    Environment,
    FileSystemBytecodeCache,
    FileSystemLoader,
    select_autoescape,
)
from pydantic import ValidationError

from stafett.config import Settings, get_settings
from stafett.domain.jobs.models import utcnow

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


# Status -> CSS modifier. Keeps colour semantics in one place so a template
# never hardcodes a token: queued muted, delivering signal, retrying amber,
# delivered green, dead red.
STATUS_CLASSES: Mapping[str, str] = {
    "queued": "st-queued",
    "delivering": "st-delivering",
    "retrying": "st-retrying",
    "retry": "st-retrying",
    "delivered": "st-delivered",
    "dead": "st-dead",
    "canceled": "st-canceled",
}


def status_class(status: object) -> str:
    return STATUS_CLASSES.get(str(status), "st-queued")


def short_id(value: object) -> str:
    digits = str(value).replace("-", "")
    return f"jb_{digits[:6]}"


def endpoint(url: object) -> str:
    parts = urlsplit(str(url))
    host = parts.hostname or ""
    if parts.port:
        host = f"{host}:{parts.port}"
    path = parts.path.rstrip("/")
    return f"{host}{path}" if path else host


def host(url: object) -> str:
    parts = urlsplit(str(url))
    name = parts.hostname or str(url)
    return f"{name}:{parts.port}" if parts.port else name


def clocktime(value: datetime | None) -> str:
    return "—" if value is None else value.astimezone().strftime("%H:%M:%S")


def datestamp(value: datetime | date | None) -> str:
    """``2026-08-01``, localised for a moment and left alone for a plain date.

    A billing period is a calendar date with no time on it (ADR 0039), so there
    is nothing to convert; converting a moment is what keeps job timestamps
    readable. ``datetime`` is a subclass of ``date``, so it is tested first.
    """
    if value is None:
        return "—"
    if isinstance(value, datetime):
        return value.astimezone().strftime("%Y-%m-%d")
    return value.strftime("%Y-%m-%d")


def _humanise(seconds: float) -> str:
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m"
    if seconds < 86_400:
        return f"{seconds // 3600}h"
    return f"{seconds // 86_400}d"


def relative(value: datetime | None) -> str:
    if value is None:
        return "—"
    delta = (utcnow() - value).total_seconds()
    if delta < 1:
        return "just now"
    return f"{_humanise(delta)} ago"


def countdown(value: datetime | None) -> str:
    if value is None:
        return "—"
    delta = (value - utcnow()).total_seconds()
    return "due now" if delta <= 0 else f"in {_humanise(delta)}"


def compact(value: object) -> str:
    try:
        number = int(value)  # type: ignore[call-overload]
    except TypeError, ValueError:
        return "—"
    if number < 10_000:
        return f"{number:,}"
    if number < 1_000_000:
        return f"{number / 1_000:.1f}k".replace(".0k", "k")
    return f"{number / 1_000_000:.1f}M".replace(".0M", "M")


def latency(value: object) -> str:
    return "—" if value is None else f"{value}ms"


def money(cents: object) -> str:
    """Integer cents as ``$1.23``. Prices are USD (ADR 0039)."""
    try:
        amount = int(cents)  # type: ignore[call-overload]
    except TypeError, ValueError:
        return "—"
    return f"${amount / 100:,.2f}"


def bytesize(value: object) -> str:
    """``1.4 GB`` for metered payload, in the decimal units the price bills."""
    try:
        size = int(value)  # type: ignore[call-overload]
    except TypeError, ValueError:
        return "—"
    for unit, scale in (("GB", 1_000_000_000), ("MB", 1_000_000), ("kB", 1_000)):
        if size >= scale:
            return f"{size / scale:.2f} {unit}"
    return f"{size} B"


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
    environment.filters.update(
        status_class=status_class,
        short_id=short_id,
        endpoint=endpoint,
        host=host,
        clocktime=clocktime,
        datestamp=datestamp,
        relative=relative,
        countdown=countdown,
        compact=compact,
        latency=latency,
        money=money,
        bytesize=bytesize,
    )
    # Cross-origin links: the site, the control plane, and the API each answer
    # on their own host (ADR 0047), so a template that points at another one
    # cannot use a root-relative path.
    environment.globals.update(
        site_url=site_url,
        app_url=app_url,
        api_url=api_url,
    )
    return environment
