# Tier 1 pre-signup legal drafts

**Not legal advice.** Draft only, written by the engineering side to unblock a
soft/free-tier launch. Have a Norwegian technology lawyer review before any
paid tenant or GA (same requirement as `abuse-and-liability.md:5-6` (at commit `a576927`)). Do not
represent these to customers as final.

Companion to `abuse-and-liability.md` (at commit `a576927`) (control #7, AUP + indemnity + unilateral
suspension) and `gdpr.md` (subject rights, retention). Drafted 2026-08-09.

## Contact bundling decision — correction

Earlier notes claimed ADR 0034 "named four separate mailboxes (`abuse@`,
`security@`, `legal@`, `privacy@`)". Re-read of
`notes/decisions/0034-delivery-attribution-headers.md` (at `a576927`; now ADR 0054) in full: it never
names four mailboxes. It ships one `/abuse` contact page/address. The "four"
comes from `abuse.html`'s "Security and legal" section
(`backend/src/stafett/adapters/web/templates/abuse.html:124-132`), which
routes four *categories of concern* — abuse reports, security
vulnerabilities, legal/law-enforcement requests, data-protection questions —
to that one address, "for now." There was never a separate-mailboxes design
to bundle away; the code has been single-address from the start.

Decision, corrected: keep the one address, **`abuse@stafett.dev`**, which is
what `/abuse`, `/terms`, and `/privacy` already use. Revisit only if a
customer's security team requires a dedicated `security@` alias (common ask
once a customer runs their own vulnerability disclosure program) — not
because anything today is "four mailboxes bundled to one."

## Cookie assessment (no consent banner needed)

Checked `backend/src/stafett/app.py:93-99` and grepped the codebase for
cookie-setting code: the only cookie Stafett sets is the `__Host-`-prefixed
session cookie used for control-plane login (ADR 0022, ADR 0042). No
analytics, advertising, or third-party tracking cookies exist.

Under ekomloven § 2-7b (Norway's implementation of the ePrivacy Directive),
cookies "strictly necessary" to provide a service the user explicitly
requested are exempt from consent — a login session cookie qualifies. **No
cookie-consent banner is required today.** The only obligation is
*disclosure*, which the Privacy Policy draft below covers. If analytics,
marketing pixels, or third-party embeds are ever added, this reassessment is
void and a consent banner becomes required before those cookies fire.

TODO if that changes: add a cookie-consent gate before any non-essential
cookie is set, and expand the Privacy Policy cookie table.

## Draft: Terms of Service

> Stafett Terms of Service (DRAFT — pending legal review)
>
> 1. **The service.** Stafett accepts a payload and an HTTPS destination URL
>    from you and delivers it there, with retries, on an at-least-once basis.
>    Stafett is pre-alpha; availability, retention, and feature scope can
>    change without notice until GA.
> 2. **Your account.** You are responsible for activity under your account
>    and for keeping your credentials and API tokens confidential.
> 3. **Acceptable use.** You may only direct deliveries at destinations you
>    own or are authorised to send traffic to. You will not use Stafett to
>    generate load, stress, or denial-of-service traffic against any
>    destination, to deliver unlawful content, or to circumvent a
>    destination's rate limiting or access controls. We may inspect delivery
>    metadata (destination host, rates, response codes) to detect abuse; we do
>    not inspect payload content for this purpose.
> 4. **Suspension.** We may suspend or terminate your account, without prior
>    notice, if we reasonably believe you are violating Section 3 or exposing
>    us or a third party to legal or operational risk. We will tell you why,
>    when we can do so without compromising an investigation.
> 5. **Your responsibility for destinations.** You control what your
>    destination does with delivered payloads. We are not responsible for
>    how a third-party destination processes, stores, or acts on payload
>    content.
> 6. **Indemnity.** You will indemnify Stafett against claims arising from
>    payloads you send or destinations you direct them to, except to the
>    extent caused by our own breach of these terms.
> 7. **No warranty; limitation of liability.** The service is provided
>    "as is" during the pre-alpha/free period. To the extent permitted by
>    Norwegian law, our liability for any claim is limited to the fees you
>    paid us in the preceding 3 months (currently NOK 0 on the free tier).
> 8. **Changes.** We may update these terms; continued use after a change
>    means you accept the update. Material changes will be announced on
>    `stafett.dev`.
> 9. **Governing law.** Norwegian law, Norwegian venue.
> 10. **Contact.** `abuse@stafett.dev`.

## Draft: Privacy Policy

> Stafett Privacy Policy (DRAFT — pending legal review)
>
> **Roles.** For payload content you send through Stafett, you are the
> controller and Stafett is your processor (GDPR Art 28). For account data
> (your email, login sessions, billing status), Stafett is the controller.
>
> **What we collect.**
> - Account: email address, session cookie, API tokens you create.
> - Delivery metadata: destination host, timestamps, response codes, retry
>   counts, the opaque `stafett-tenant` token attached to your deliveries.
> - Payload content you submit for delivery, held only as long as needed to
>   attempt and retry delivery.
>
> **Cookies.** One cookie: a `__Host-`-prefixed session cookie, strictly
> necessary to keep you logged into the control plane. No analytics,
> advertising, or third-party tracking cookies. This cookie is exempt from
> consent under ekomloven § 2-7b; we disclose it here rather than asking you
> to opt in.
>
> **Subprocessors.** Fly.io (hosting, Postgres), Resend (transactional email
> for login links). [Open: subprocessor register and each provider's DPA
> terms are not yet finalised — see `gdpr.md`. Do not represent this list as
> complete until that work lands.]
>
> **Retention and deletion.** [Open, honestly: as of this draft, cancelling a
> job stops delivery but does not yet hard-delete it, and there is no
> self-serve tenant purge. Do not publish a stronger deletion promise than
> the code currently keeps — see `gdpr.md` finding #1. Update this section
> the same day hard-delete ships.]
>
> **Your rights.** You can request access to or deletion of your account
> data by writing to `abuse@stafett.dev`. [Open: deletion requests are
> currently handled manually; see `gdpr.md` for the automation gap.]
>
> **International transfers.** [Open: Fly.io region and DPF/SCC status not
> yet verified — see `gdpr.md` finding #9. Do not publish a transfer
> mechanism claim until that's confirmed.]
>
> **Contact.** `abuse@stafett.dev`.

## Status

| Item | Status |
|---|---|
| Contact bundled to one address | done — matches shipped `/abuse` page |
| Cookie consent banner | not needed (strictly-necessary-only), confirmed by code audit above |
| ToS draft text | drafted above, not yet a page, not lawyer-reviewed |
| Privacy Policy draft text | drafted above, not yet a page, not lawyer-reviewed, contains honest gaps that mirror `gdpr.md` open items |
| Wiring into actual `/terms` and `/privacy` routes+templates | done — `backend/src/stafett/adapters/web/routes/public.py`, `templates/terms.html`, `templates/privacy.html`, tested in `backend/tests/test_legal_pages.py` |
| Lawyer review | not done |

Duty-page placement: Abuse/Terms/Privacy moved out of the top nav into a
shared `public_footer.html` (included on every public page except the
Swagger explorer) once adding two more links made the header nav noisy.
`backend/tests/test_web.py::test_public_header_leads_with_the_docs` now
asserts `/abuse` is absent from the nav.
