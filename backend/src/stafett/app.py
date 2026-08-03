"""Composition root: wire input/output adapters to the domain."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager

from fastapi import FastAPI

from stafett import __version__
from stafett.adapters.api import health, jobs
from stafett.adapters.persistence import open_pool
from stafett.adapters.queue import InMemoryBackend, PgQueuerBackend
from stafett.config import get_settings
from stafett.domain.jobs.ports.output import QueueBackend
from stafett.domain.jobs.service import JobService

Lifespan = Callable[[FastAPI], AbstractAsyncContextManager[None]]


def create_app(
    queue: QueueBackend | None = None,
    *,
    lifespan: Lifespan | None = None,
) -> FastAPI:
    app = FastAPI(title="Stafett", version=__version__, lifespan=lifespan)
    app.state.job_service = JobService(
        queue if queue is not None else InMemoryBackend()
    )
    app.include_router(health.router)
    app.include_router(jobs.router)
    return app


@asynccontextmanager
async def production_lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    async with open_pool(str(settings.database_url)) as pool:
        app.state.job_service = JobService(PgQueuerBackend(pool))
        yield


app = create_app(lifespan=production_lifespan)
