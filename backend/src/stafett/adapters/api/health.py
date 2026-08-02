"""Liveness endpoint. No database dependency."""

from __future__ import annotations

from fastapi import APIRouter

from stafett import __version__
from stafett.adapters.api.schemas import HealthResponse

router = APIRouter(tags=["ops"])


@router.get("/health")
async def health() -> HealthResponse:
    return HealthResponse(status="ok", version=__version__)
