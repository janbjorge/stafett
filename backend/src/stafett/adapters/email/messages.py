"""The messages Stafett sends. Today: one.

Copy lives in an adapter, not the domain: it is presentation, and it is the
thing most likely to be rewritten by whoever owns the product voice.
"""

from __future__ import annotations

import html

from stafett.domain.email import EmailAddress, EmailMessage

LOGIN_SUBJECT = "Your Stafett login link"
NEW_ACCOUNT_SUBJECT = "Confirm your email to finish setting up Stafett"


def login_link_email(
    *,
    to: EmailAddress,
    url: str,
    ttl_minutes: int,
    is_new_account: bool,
) -> EmailMessage:
    """Compose the magic-link mail.

    A new account gets different wording for one reason: somebody who never
    signed up needs to be told that clicking creates an account, and somebody
    who did needs to be told nothing at all.
    """
    lead = (
        "Someone — hopefully you — asked to create a Stafett account with this "
        "address. Open the link below to confirm it and get your dashboard."
        if is_new_account
        else "Open the link below to sign in to your Stafett dashboard."
    )
    expiry = (
        f"The link works once and expires in {ttl_minutes} minutes. "
        "If you did not ask for it, ignore this email — nothing was created "
        "and nobody can sign in."
    )
    text = f"{lead}\n\n{url}\n\n{expiry}\n"
    safe_url = html.escape(url, quote=True)
    body = (
        '<html><body style="font-family: system-ui, sans-serif; line-height: 1.5">'
        f"<p>{html.escape(lead)}</p>"
        f'<p><a href="{safe_url}">Sign in to Stafett</a></p>'
        f"<p>{html.escape(expiry)}</p>"
        f'<p style="color:#666;font-size:0.9em">If the button does not work, '
        f"paste this into your browser:<br>{safe_url}</p>"
        "</body></html>"
    )
    return EmailMessage(
        to=to,
        subject=NEW_ACCOUNT_SUBJECT if is_new_account else LOGIN_SUBJECT,
        text=text,
        html=body,
    )
