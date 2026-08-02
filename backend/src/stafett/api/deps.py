"""Shared FastAPI dependencies.

The queue backend lives on ``app.state`` so the engine is chosen at wiring time
(InMemory for tests/dev, pgqueuer in prod) without endpoints knowing which.
"""

from __future__ import annotations

from fastapi import Request

from stafett.models import TenantId
from stafett.queue import QueueBackend


def get_backend(request: Request) -> QueueBackend:
    backend: QueueBackend = request.app.state.queue
    return backend


# Placeholder until per-tenant auth (API keys) lands. The slice runs
# single-tenant, but tenant_id is threaded through from day one (decision 0004).
DEFAULT_TENANT: TenantId = "default"


def current_tenant() -> TenantId:
    return DEFAULT_TENANT
