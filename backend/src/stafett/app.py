"""FastAPI application factory.

Keep this thin: wiring only. Endpoint logic lives under ``stafett.api`` and
product behavior under ``stafett.delivery`` / the domain.
"""

from __future__ import annotations

from fastapi import FastAPI

from stafett import __version__
from stafett.api import health


def create_app() -> FastAPI:
    app = FastAPI(title="Stafett", version=__version__)
    app.include_router(health.router)
    return app


app = create_app()
