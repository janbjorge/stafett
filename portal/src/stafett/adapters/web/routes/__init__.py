"""Server-rendered control plane and docs shell.

Pages are Jinja2 templates driven by htmx: navigation is boosted. There is no
client-side state beyond form inputs.

Each module below registers its routes on ``router``/``public_router`` at
import time; importing them here is what mounts the control plane.
"""

from __future__ import annotations

from stafett.adapters.web.routes import account, auth, overview, public
from stafett.adapters.web.routes._shared import public_router, router, static

__all__ = [
    "account",
    "auth",
    "overview",
    "public",
    "public_router",
    "router",
    "static",
]
