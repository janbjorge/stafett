"""Serve the repository's Markdown docs through the app shell.

``/docs`` renders the same files that make up the public documentation, so the
sidebar's Quickstart and API reference links resolve inside the dashboard
instead of pointing off-site. The directory is optional: an image that does not
bundle ``docs/`` simply has no documentation routes.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from pydantic import ValidationError

from stafett.config import get_settings

# backend/src/stafett/adapters/web/docs.py -> repository root. Correct when
# running from a checkout; a container image sets STAFETT_DOCS_DIR instead,
# because the docs are not part of the installed package.
REPO_DOCS = Path(__file__).parents[5] / "docs"

# Reading order for the sidebar. Anything not listed follows alphabetically, so
# a new doc appears without touching this file.
PREFERRED_ORDER = (
    "getting-started",
    "api-reference",
    "configuration",
    "deployment",
    "when-not-to-use",
    "troubleshooting",
)

# The dashboard sidebar uses the product's wording, which is not always the
# document's own H1. Anything unlisted falls back to the H1 or the filename.
NAV_LABELS = {
    "getting-started": "Quickstart",
    "api-reference": "API reference",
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
    return NAV_LABELS.get(
        path.stem, path.stem.replace("-", " ").capitalize()
    )


def directory() -> Path:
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

    pages = [
        DocPage(slug=path.stem, title=_title_of(path), path=path)
        for path in sorted(docs.glob("*.md"))
    ]

    def rank(page: DocPage) -> tuple[int, str]:
        try:
            return (PREFERRED_ORDER.index(page.slug), "")
        except ValueError:
            return (len(PREFERRED_ORDER), page.slug)

    return tuple(sorted(pages, key=rank))


def read(page: DocPage) -> str:
    return page.path.read_text(encoding="utf-8")
