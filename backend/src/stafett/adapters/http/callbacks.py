"""httpx2 output adapter for callback delivery."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

import httpx2

from stafett.domain.jobs.delivery import CallbackResult
from stafett.domain.jobs.errors import CallbackDeliveryError
from stafett.domain.jobs.ports.output import CallbackClientPort

MAX_RESPONSE_SNIPPET_BYTES = 512


@dataclass(frozen=True, slots=True)
class HttpxCallbackClient(CallbackClientPort):
    client: httpx2.AsyncClient

    async def post(
        self,
        callback_url: str,
        *,
        payload: object,
        headers: Mapping[str, str],
    ) -> CallbackResult:
        try:
            response = await self.client.post(
                callback_url,
                json=payload,
                headers=headers,
            )
        except httpx2.HTTPError as exc:
            raise CallbackDeliveryError(type(exc).__name__) from exc
        snippet = response.content[:MAX_RESPONSE_SNIPPET_BYTES].decode(
            response.encoding or "utf-8",
            errors="replace",
        )
        return CallbackResult(
            status_code=response.status_code,
            body_snippet=snippet or None,
        )
