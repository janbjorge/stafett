from __future__ import annotations

from fastapi import APIRouter

from stafett import __version__

router = APIRouter(tags=["ops"])


@router.get("/health", include_in_schema=False)
async def health() -> dict[str, str]:
    """Liveness probe. No authentication or database needed."""
    return {"status": "ok", "version": __version__}
