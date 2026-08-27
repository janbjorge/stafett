"""Server-rendered control plane and docs shell.

Pages are Jinja2 templates driven by htmx: navigation is boosted, tables refresh
themselves from fragment endpoints, and live job transitions arrive over SSE.
There is no client-side state beyond form inputs and checkbox selection.

Each module below registers its routes on ``router``/``public_router`` at
import time; importing them here is what mounts the control plane.
"""

from __future__ import annotations

from stafett.adapters.web.routes import auth, jobs, public, tokens_billing
from stafett.adapters.web.routes._shared import (
    api_docs_router,
    public_router,
    router,
    static,
)
from stafett.adapters.web.routes.jobs import job_event_stream

__all__ = [
    "api_docs_router",
    "auth",
    "job_event_stream",
    "jobs",
    "public",
    "public_router",
    "router",
    "static",
    "tokens_billing",
]
