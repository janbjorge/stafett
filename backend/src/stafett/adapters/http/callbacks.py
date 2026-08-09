"""httpx2 output adapter for callback delivery."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

import httpx2
import orjson

from stafett import __version__
from stafett.adapters.http.signing import StandardWebhooksSigner
from stafett.domain.jobs.delivery import CallbackResult
from stafett.domain.jobs.errors import CallbackDeliveryError
from stafett.domain.jobs.headers import strip_denied
from stafett.domain.jobs.models import TENANT_HEADER, TenantId
from stafett.domain.jobs.ports.output import CallbackClientPort

MAX_RESPONSE_SNIPPET_BYTES = 512

# Deliveries leave our IPs, so to a destination operator this traffic is
# Stafett (ADR 0034). The contact URL is the one thing in the request that
# tells them where to complain, so it ships on every attempt.
USER_AGENT = f"Stafett/{__version__} (+https://stafett.dev/abuse)"


@dataclass(frozen=True, slots=True)
class HttpxCallbackClient(CallbackClientPort):
    client: httpx2.AsyncClient
    signer: StandardWebhooksSigner

    async def post(
        self,
        url: str,
        *,
        payload: object,
        headers: Mapping[str, str],
        msg_id: str,
        tenant_id: TenantId,
    ) -> CallbackResult:
        body = orjson.dumps(payload)
        request_headers = {
            # Stored rows can predate the enqueue-time denylist, so the strip
            # runs here too rather than trusting what was written.
            **strip_denied(dict(headers)),
            "content-type": "application/json",
            "user-agent": USER_AGENT,
            # The tenant id itself, which is publishable because it is minted
            # opaque and carries nothing about the account (ADR 0035).
            TENANT_HEADER: str(tenant_id),
            **self.signer.sign_headers(msg_id, body),
        }
        try:
            response = await self.client.post(
                url,
                content=body,
                headers=request_headers,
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
            request_bytes=len(body),
        )
