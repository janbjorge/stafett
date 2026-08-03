"""Liveness endpoint. No database dependency."""

from __future__ import annotations

from fastapi import APIRouter

from stafett import __version__
from stafett.adapters.api.schemas import HealthResponse

router = APIRouter(tags=["ops"])


@router.get(
    "/health",
    include_in_schema=False,
    summary="Liveness probe",
    response_description="The service is up. No authentication or database needed.",
)
async def health() -> HealthResponse:
    return HealthResponse(status="ok", version=__version__)
