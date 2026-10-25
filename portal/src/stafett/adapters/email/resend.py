"""Resend output adapter for the ``EmailSender`` port.

Resend's REST API is one POST with a JSON body, so this calls it with the
``httpx2`` client we already depend on rather than pulling in the vendor SDK:
one fewer dependency, and the same pooled client and timeout policy as callback
delivery. Swapping providers means writing a sibling module, not touching a
call site.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import httpx2
import orjson

from stafett.domain.email import EmailDeliveryError, EmailMessage, EmailSender

RESEND_ENDPOINT = "https://api.resend.com/emails"

# Enough of the provider's refusal to debug a misconfigured domain, capped so a
# long error page cannot land in the logs.
MAX_ERROR_SNIPPET_BYTES = 256


@dataclass(frozen=True, slots=True)
class ResendEmailSender(EmailSender):
    """Send through Resend as ``sender``.

    ``sender`` is the verified ``From`` identity, e.g. ``Stafett
    <login@stafett.dev>``. Resend rejects anything on a domain that has not
    been verified in the account, which is a deployment concern, not ours.
    """

    client: httpx2.AsyncClient
    api_key: str = field(repr=False)
    sender: str
    endpoint: str = RESEND_ENDPOINT

    async def send(self, message: EmailMessage) -> None:
        body: dict[str, object] = {
            "from": self.sender,
            "to": [str(message.to)],
            "subject": message.subject,
            "text": message.text,
        }
        if message.html is not None:
            body["html"] = message.html

        try:
            response = await self.client.post(
                self.endpoint,
                content=orjson.dumps(body),
                headers={
                    "authorization": f"Bearer {self.api_key}",
                    "content-type": "application/json",
                },
            )
        except httpx2.HTTPError as exc:
            # The exception type only; a URL or address never reaches a log.
            raise EmailDeliveryError(
                f"resend request failed: {type(exc).__name__}"
            ) from exc

        if response.status_code >= 400:
            snippet = response.content[:MAX_ERROR_SNIPPET_BYTES].decode(
                response.encoding or "utf-8", errors="replace"
            )
            raise EmailDeliveryError(
                f"resend returned {response.status_code}: {snippet}"
            )
