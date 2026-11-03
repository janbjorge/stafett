"""Serve the worker's Helm chart repository at ``/charts``.

The source repository is private, so the site hosts the chart until it is
published to a registry (notes/release-plan.md). The image runs ``helm
package`` and ``helm repo index`` at build time and sets
``STAFETT_CHARTS_DIR``. The index uses relative URLs, so the repository works
on whichever origin serves it. ``values.yaml``, ``values.schema.json``, and
``install.yaml`` (the plain manifest) sit next to the package for people to
read.
"""

from __future__ import annotations

import os
from pathlib import Path

from starlette.responses import Response
from starlette.staticfiles import StaticFiles
from starlette.types import Scope

# portal/src/stafett/adapters/web/charts.py -> the chart in the checkout, for
# runs without a built charts directory.
REPO_CHART = Path(__file__).parents[5] / "deploy" / "helm" / "stafett-worker"


def directory() -> Path | None:
    # Read from the environment, not Settings: site-only containers omit the
    # settings the full model requires, and the site must still serve charts.
    configured = os.environ.get("STAFETT_CHARTS_DIR")
    if not configured:
        return None
    path = Path(configured)
    return path if path.is_dir() else None


def values_yaml() -> str | None:
    """The chart's ``values.yaml``: the copy served at ``/charts``, else the
    checkout's. ``None`` when neither exists."""
    served = directory()
    for path in (
        served / "values.yaml" if served is not None else None,
        REPO_CHART / "values.yaml",
    ):
        if path is not None and path.is_file():
            return path.read_text(encoding="utf-8")
    return None


class ChartFiles(StaticFiles):
    """Serve YAML as plain text.

    ``application/yaml``, Python's guess, makes a browser download
    ``values.yaml`` instead of showing it. Helm ignores the content type.
    """

    def file_response(
        self,
        full_path: str | os.PathLike[str],
        stat_result: os.stat_result,
        scope: Scope,
        status_code: int = 200,
    ) -> Response:
        response = super().file_response(full_path, stat_result, scope, status_code)
        if str(full_path).endswith(".yaml"):
            response.headers["content-type"] = "text/plain; charset=utf-8"
        return response
