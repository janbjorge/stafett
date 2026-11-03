"""Serve the worker's Helm chart repository at ``/charts``.

The source repository is private, so the site hosts the chart until it is
published to a registry (notes/release-plan.md). The image runs ``helm
package`` and ``helm repo index`` at build time and sets
``STAFETT_CHARTS_DIR``. The index uses relative URLs, so the repository works
on whichever origin serves it.
"""

from __future__ import annotations

import os
from pathlib import Path


def directory() -> Path | None:
    # Read from the environment, not Settings: site-only containers omit the
    # settings the full model requires, and the site must still serve charts.
    configured = os.environ.get("STAFETT_CHARTS_DIR")
    if not configured:
        return None
    path = Path(configured)
    return path if path.is_dir() else None
