"""Senders for the cases where no provider is configured.

Three of them, because "no provider" means three different things: a test that
wants to assert on the message, a laptop that wants the link without an API
key, and a deployment that simply cannot send mail and should say so rather
than pretend.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence

from stafett.domain.email import EmailDeliveryError, EmailMessage, EmailSender

_log = logging.getLogger(__name__)


class MemoryEmailSender(EmailSender):
    """Collect messages in the process. For tests and nothing else."""

    def __init__(self) -> None:
        self._sent: list[EmailMessage] = []

    async def send(self, message: EmailMessage) -> None:
        self._sent.append(message)

    @property
    def sent(self) -> Sequence[EmailMessage]:
        return tuple(self._sent)

    @property
    def last(self) -> EmailMessage | None:
        return self._sent[-1] if self._sent else None

    def clear(self) -> None:
        self._sent.clear()


class LoggingEmailSender(EmailSender):
    """Write the message to the log instead of sending it.

    **Development only, and it must stay that way.** The body of a login mail
    contains a working credential, so this puts one in the log on purpose —
    that is the whole point on a laptop with no API key, and a disqualifying
    property anywhere else. The composition root only wires it when
    ``STAFETT_EMAIL_LOG_LINKS`` is explicitly set.
    """

    async def send(self, message: EmailMessage) -> None:
        _log.warning(
            "Email not sent (no provider configured). To: %s\nSubject: %s\n%s",
            message.to,
            message.subject,
            message.text,
        )


class UnconfiguredEmailSender(EmailSender):
    """Refuse every message, because no provider is wired up.

    The default. A deployment without ``STAFETT_RESEND_API_KEY`` cannot do
    passwordless login, and the login page says so instead of leaving somebody
    waiting for mail that was never going to arrive.
    """

    async def send(self, message: EmailMessage) -> None:
        raise EmailDeliveryError(
            "no email provider is configured: set STAFETT_RESEND_API_KEY and "
            "STAFETT_EMAIL_FROM"
        )
