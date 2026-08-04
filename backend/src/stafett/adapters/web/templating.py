"""Jinja2 environment and display filters for the control plane.

The environment is built once at import of the router and reused for every
request: templates are compiled on first use, cached in memory, and cached
across processes via a bytecode cache so a fresh worker does not recompile.

Every filter here is presentation-only. None of them accept a job payload,
callback URL with credentials, or signing key.
"""

from __future__ import annotations

import hashlib
import tempfile
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from jinja2 import (
    Environment,
    FileSystemBytecodeCache,
    FileSystemLoader,
    select_autoescape,
)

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
    """Content-addressed URL for a static asset."""
    digest = ASSET_DIGESTS.get(path)
    return f"/static/{path}?v={digest}" if digest else f"/static/{path}"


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
    """Render a job UUID the way the design does: ``jb_9f2a1c``."""
    digits = str(value).replace("-", "")
    return f"jb_{digits[:6]}"


def endpoint(url: object) -> str:
    """Host plus path, with scheme and any credentials or query dropped."""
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


def datestamp(value: datetime | None) -> str:
    return "—" if value is None else value.astimezone().strftime("%Y-%m-%d")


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
    """``12s ago`` / ``4m ago``, as the tables in the design show."""
    if value is None:
        return "—"
    delta = (utcnow() - value).total_seconds()
    if delta < 1:
        return "just now"
    return f"{_humanise(delta)} ago"


def countdown(value: datetime | None) -> str:
    """``in 37s`` for the next-retry fact, or ``—`` when nothing is pending."""
    if value is None:
        return "—"
    delta = (value - utcnow()).total_seconds()
    return "due now" if delta <= 0 else f"in {_humanise(delta)}"


def compact(value: object) -> str:
    """``48.2k`` for large counters, exact numbers below 10,000."""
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
    )
    return environment
