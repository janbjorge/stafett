"""Liveness endpoint. No DB dependency — used by Fly/Compose healthchecks."""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

router = APIRouter()


class Health(BaseModel):
    status: str
    version: str


@router.get("/health", tags=["ops"])
async def health() -> Health:
    from stafett import __version__

    return Health(status="ok", version=__version__)
