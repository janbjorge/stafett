"""httpx output adapter for callback delivery."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

import httpx

from stafett.domain.jobs.errors import CallbackDeliveryError
from stafett.domain.jobs.ports.output import CallbackClientPort


@dataclass(frozen=True, slots=True)
class HttpxCallbackClient(CallbackClientPort):
    client: httpx.AsyncClient

    async def post(
        self,
        callback_url: str,
        *,
        payload: object,
        headers: Mapping[str, str],
    ) -> int:
        try:
            response = await self.client.post(
                callback_url,
                json=payload,
                headers=headers,
            )
        except httpx.HTTPError as exc:
            raise CallbackDeliveryError from exc
        return response.status_code
