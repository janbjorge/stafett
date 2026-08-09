"""Outbound email: the port, the message it carries, and address handling.

Stafett sends very little mail — today only the login link — so the port stays
deliberately small: one message, one recipient, no attachments, no templates.
A provider adapter (``adapters/email/``) implements ``EmailSender``; nothing in
the domain knows which provider is wired in.

The sender identity (the ``From`` address and any provider credential) belongs
to the adapter, not the message, so switching providers or domains never
touches a call site.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import NewType, Protocol

EmailAddress = NewType("EmailAddress", str)

# The RFC-compliant grammar is not worth implementing: a stricter-than-RFC
# pattern rejects a handful of addresses nobody uses and, more usefully, rejects
# the typos and injection attempts an input box actually receives. The final
# arbiter is whether the provider delivers to it.
_ADDRESS = re.compile(r"^[^@\s,;<>\"]+@[^@\s,;<>\".]+(\.[^@\s,;<>\".]+)+$")

# RFC 5321's cap on a whole address.
MAX_EMAIL_LENGTH = 254

# Header injection: a newline in a display name or address would let a caller
# append headers of its own. Nothing legitimate contains one.
_FORBIDDEN_IN_HEADER = ("\r", "\n")


class InvalidEmailAddressError(ValueError):
    """Raised when a string cannot be used as an email address."""

    def __init__(self) -> None:
        # Deliberately not echoing the input: it ends up in rendered HTML and
        # in logs, and it is user-controlled.
        super().__init__("that does not look like an email address")


def normalize_email(raw: str) -> EmailAddress:
    """Return the canonical form of ``raw``, or raise ``InvalidEmailAddressError``.

    Case is folded because a login form is typed by a human and mail hosts do
    not distinguish it in practice, and because the account lookup has to agree
    with the uniqueness constraint in the database.
    """
    candidate = raw.strip().lower()
    if not candidate or len(candidate) > MAX_EMAIL_LENGTH:
        raise InvalidEmailAddressError()
    if any(char in candidate for char in _FORBIDDEN_IN_HEADER):
        raise InvalidEmailAddressError()
    if not _ADDRESS.match(candidate):
        raise InvalidEmailAddressError()
    return EmailAddress(candidate)


@dataclass(frozen=True, slots=True)
class EmailMessage:
    """One message to one recipient.

    ``text`` is mandatory and ``html`` optional, in that order on purpose: a
    login mail has to survive a plain-text client, and the text part is what a
    spam filter reads when the HTML part looks like marketing.
    """

    to: EmailAddress
    subject: str
    text: str
    html: str | None = None

    def __post_init__(self) -> None:
        if any(char in self.subject for char in _FORBIDDEN_IN_HEADER):
            raise ValueError("subject must not contain a line break")


class EmailDeliveryError(Exception):
    """The provider refused or failed to accept a message.

    Carries no address and no credential: it is logged, and neither belongs in
    a log line.
    """


class EmailSender(Protocol):
    """Output port for transactional email."""

    async def send(self, message: EmailMessage) -> None:
        """Hand the message to the provider.

        Raises ``EmailDeliveryError`` when the provider did not accept it.
        Accepting is not delivering: a provider queues and may still bounce.
        """
        ...
