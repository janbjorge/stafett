"""Composition root: wire input/output adapters to the domain."""

from __future__ import annotations

from fastapi import FastAPI

from stafett import __version__
from stafett.adapters.api import health, jobs
from stafett.adapters.queue import InMemoryBackend
from stafett.domain.jobs.ports.output import QueueBackend
from stafett.domain.jobs.service import JobService


def create_app(queue: QueueBackend | None = None) -> FastAPI:
    queue_adapter = queue if queue is not None else InMemoryBackend()
    app = FastAPI(title="Stafett", version=__version__)
    app.state.job_service = JobService(queue_adapter)
    app.include_router(health.router)
    app.include_router(jobs.router)
    return app


app = create_app()
