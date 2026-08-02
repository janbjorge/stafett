"""FastAPI application factory.

Keep this thin: wiring only. Endpoint logic lives under ``stafett.api`` and
product behavior under ``stafett.delivery`` / the domain.
"""

from __future__ import annotations

from fastapi import FastAPI

from stafett import __version__
from stafett.api import enqueue, health, jobs
from stafett.queue import InMemoryBackend, QueueBackend


def create_app(backend: QueueBackend | None = None) -> FastAPI:
    app = FastAPI(title="Stafett", version=__version__)
    app.state.queue = backend if backend is not None else InMemoryBackend()
    app.include_router(health.router)
    app.include_router(enqueue.router)
    app.include_router(jobs.router)
    return app


app = create_app()
