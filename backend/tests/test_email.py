"""Address handling, message composition, and the Resend output adapter."""

from __future__ import annotations

import httpx2
import orjson
import pytest

from stafett.adapters.email.local import (
    MemoryEmailSender,
    UnconfiguredEmailSender,
)
from stafett.adapters.email.messages import login_link_email
from stafett.adapters.email.resend import ResendEmailSender
from stafett.domain.email import (
    EmailAddress,
    EmailDeliveryError,
    EmailMessage,
    InvalidEmailAddressError,
    normalize_email,
)

SENDER = "Stafett <login@stafett.dev>"


def _message(to: str = "person@example.com") -> EmailMessage:
    return EmailMessage(
        to=EmailAddress(to),
        subject="Your Stafett login link",
        text="https://stafett.dev/login/verify?token=stl_abc",
    )


# ------------------------------------------------------------------ addresses


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Person@Example.COM", "person@example.com"),
        ("  person@example.com  ", "person@example.com"),
        ("first.last+tag@sub.example.co.uk", "first.last+tag@sub.example.co.uk"),
    ],
)
def test_normalize_email_folds_case_and_trims(raw: str, expected: str) -> None:
    assert normalize_email(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "person",
        "person@",
        "@example.com",
        "person@example",
        "person@@example.com",
        "two people@example.com",
        "person@example.com, other@example.com",
        # Header injection: a newline would let the input append its own
        # headers to the outgoing message.
        "person@example.com\nbcc: victim@example.com",
        "a" * 250 + "@example.com",
    ],
)
def test_normalize_email_rejects_junk(raw: str) -> None:
    with pytest.raises(InvalidEmailAddressError):
        normalize_email(raw)


def test_normalize_email_error_does_not_echo_the_input() -> None:
    """The message is rendered into HTML, so it must not carry user input."""
    with pytest.raises(InvalidEmailAddressError) as caught:
        normalize_email("<script>alert(1)</script>")
    assert "script" not in str(caught.value)


def test_subject_cannot_carry_a_line_break() -> None:
    with pytest.raises(ValueError, match="line break"):
        EmailMessage(
            to=EmailAddress("person@example.com"),
            subject="Hello\r\nbcc: victim@example.com",
            text="body",
        )


# -------------------------------------------------------------------- copy


def test_login_email_carries_the_link_in_both_parts() -> None:
    url = "https://stafett.dev/login/verify?token=stl_abc&next=%2Fapp"
    message = login_link_email(
        to=EmailAddress("person@example.com"),
        url=url,
        ttl_minutes=15,
        is_new_account=False,
    )
    assert url in message.text
    assert message.html is not None
    # Escaped in the HTML part: the raw ampersand would be invalid markup.
    assert "token=stl_abc&amp;next=%2Fapp" in message.html
    assert "15 minutes" in message.text


def test_new_account_email_says_an_account_will_be_created() -> None:
    signup = login_link_email(
        to=EmailAddress("person@example.com"),
        url="https://stafett.dev/login/verify?token=stl_abc",
        ttl_minutes=15,
        is_new_account=True,
    )
    signin = login_link_email(
        to=EmailAddress("person@example.com"),
        url="https://stafett.dev/login/verify?token=stl_abc",
        ttl_minutes=15,
        is_new_account=False,
    )
    assert signup.subject != signin.subject
    assert "account" in signup.text.lower()


# ------------------------------------------------------------------- resend


async def test_resend_posts_the_documented_payload() -> None:
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(200, json={"id": "re_123"})

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler)) as client:
        await ResendEmailSender(client=client, api_key="re_secret", sender=SENDER).send(
            _message()
        )

    (request,) = seen
    assert str(request.url) == "https://api.resend.com/emails"
    assert request.headers["authorization"] == "Bearer re_secret"
    body = orjson.loads(request.content)
    assert body == {
        "from": SENDER,
        "to": ["person@example.com"],
        "subject": "Your Stafett login link",
        "text": "https://stafett.dev/login/verify?token=stl_abc",
    }


async def test_resend_includes_html_when_present() -> None:
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(200, json={"id": "re_123"})

    message = login_link_email(
        to=EmailAddress("person@example.com"),
        url="https://stafett.dev/login/verify?token=stl_abc",
        ttl_minutes=15,
        is_new_account=False,
    )
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler)) as client:
        await ResendEmailSender(client=client, api_key="re_secret", sender=SENDER).send(
            message
        )

    body = orjson.loads(seen[0].content)
    assert "<a href=" in body["html"]


async def test_resend_error_status_raises_with_the_provider_reason() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(403, text="domain is not verified")

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler)) as client:
        sender = ResendEmailSender(client=client, api_key="re_secret", sender=SENDER)
        with pytest.raises(EmailDeliveryError, match="403.*domain is not verified"):
            await sender.send(_message())


async def test_resend_transport_failure_raises_without_leaking_details() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("unreachable", request=request)

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler)) as client:
        sender = ResendEmailSender(client=client, api_key="re_secret", sender=SENDER)
        with pytest.raises(EmailDeliveryError) as caught:
            await sender.send(_message())

    reported = str(caught.value)
    assert "ConnectError" in reported
    # Neither the credential nor the recipient belongs in a log line.
    assert "re_secret" not in reported
    assert "person@example.com" not in reported


def test_resend_repr_hides_the_api_key() -> None:
    sender = ResendEmailSender(
        client=httpx2.AsyncClient(), api_key="re_secret", sender=SENDER
    )
    assert "re_secret" not in repr(sender)


# -------------------------------------------------------------- stand-ins


async def test_memory_sender_records_what_it_was_given() -> None:
    sender = MemoryEmailSender()
    await sender.send(_message())
    assert sender.last is not None
    assert sender.last.to == "person@example.com"
    assert len(sender.sent) == 1


async def test_unconfigured_sender_refuses_rather_than_silently_dropping() -> None:
    with pytest.raises(EmailDeliveryError, match="STAFETT_RESEND_API_KEY"):
        await UnconfiguredEmailSender().send(_message())


async def test_memory_sender_can_be_emptied_between_scenarios() -> None:
    sender = MemoryEmailSender()
    await sender.send(_message())

    sender.clear()

    assert sender.sent == ()
    assert sender.last is None


async def test_the_logging_sender_writes_the_message_instead_of_sending_it(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Development only: this puts a working credential in the log on purpose.

    Asserted rather than assumed, because the config refuses to combine it with
    a real provider precisely on the strength of that behaviour.
    """
    import logging

    from stafett.adapters.email.local import LoggingEmailSender

    with caplog.at_level(logging.WARNING):
        await LoggingEmailSender().send(_message())

    assert "person@example.com" in caplog.text
    assert "token=stl_abc" in caplog.text
