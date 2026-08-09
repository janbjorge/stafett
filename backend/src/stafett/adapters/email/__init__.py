from stafett.adapters.email.local import (
    LoggingEmailSender,
    MemoryEmailSender,
    UnconfiguredEmailSender,
)
from stafett.adapters.email.messages import login_link_email
from stafett.adapters.email.resend import ResendEmailSender

__all__ = [
    "LoggingEmailSender",
    "MemoryEmailSender",
    "ResendEmailSender",
    "UnconfiguredEmailSender",
    "login_link_email",
]
