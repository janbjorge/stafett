"""Serve the public Markdown docs through the app shell.

The self-hosted worker's docs. A file in ``docs/`` is public only once it is
listed in ``PUBLIC_SLUGS``. The directory is optional: an image that does not
bundle ``docs/`` simply has no documentation routes.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from pydantic import ValidationError

from stafett.adapters.web import charts
from stafett.config import get_settings

# portal/src/stafett/adapters/web/docs.py -> repository root. Correct when
# running from a checkout; a container image sets STAFETT_DOCS_DIR instead,
# because the docs are not part of the installed package.
REPO_DOCS = Path(__file__).parents[5] / "docs"

# Public pages and their sidebar order. New Markdown stays private until it is
# deliberately added here.
PUBLIC_SLUGS = (
    "getting-started",
    "how-it-works",
    "deployment",
    "configuration",
    "api-reference",
    "operations",
    "troubleshooting",
    "when-not-to-use",
)

# The dashboard sidebar uses the product's wording, which is not always the
# document's own H1. Anything unlisted falls back to the H1 or the filename.
NAV_LABELS = {
    "getting-started": "Quickstart",
    "how-it-works": "How it works",
    "api-reference": "API reference",
    "when-not-to-use": "When not to use",
}


@dataclass(frozen=True, slots=True)
class DocPage:
    slug: str
    title: str
    path: Path

    @property
    def nav_label(self) -> str:
        return NAV_LABELS.get(self.slug, self.title)


def _title_of(path: Path) -> str:
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    # Several docs are still empty skeletons, so a filename-derived title is
    # the normal case rather than a fallback.
    return NAV_LABELS.get(path.stem, path.stem.replace("-", " ").capitalize())


def directory() -> Path:
    # Site-only containers intentionally omit the database and signing settings,
    # so the full Settings model cannot validate there. Honor the docs override
    # independently before trying the normal application configuration.
    configured_path = os.environ.get("STAFETT_DOCS_DIR")
    if configured_path:
        return Path(configured_path)

    try:
        configured = get_settings().docs_dir
    except ValidationError:
        # The docs shell is public and must render even with no environment
        # configured at all.
        configured = None
    return configured if configured is not None else REPO_DOCS


@lru_cache(maxsize=1)
def available() -> tuple[DocPage, ...]:
    """Documentation pages, in sidebar order. Cached: these files are static."""
    docs = directory()
    if not docs.is_dir():
        return ()

    paths = {path.stem: path for path in docs.glob("*.md")}
    pages = [
        DocPage(slug=slug, title=_title_of(paths[slug]), path=paths[slug])
        for slug in PUBLIC_SLUGS
        if slug in paths
    ]

    def rank(page: DocPage) -> tuple[int, str]:
        return (PUBLIC_SLUGS.index(page.slug), "")

    return tuple(sorted(pages, key=rank))


# A line in a page that the chart's values.yaml replaces, so the docs show
# the values the published chart has, comments included.
VALUES_MARKER = "<!-- values.yaml -->"


def read(page: DocPage) -> str:
    source = page.path.read_text(encoding="utf-8")
    if VALUES_MARKER not in source:
        return source
    values = charts.values_yaml()
    block = f"```yaml\n{values}```" if values is not None else ""
    return source.replace(VALUES_MARKER, block)
