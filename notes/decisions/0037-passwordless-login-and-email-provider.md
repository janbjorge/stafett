# 0037: Passwordless Login and the Email Provider Port

**Status:** accepted (2026-08-09)

## Context

ADR 0024 makes the hosted relay the product, and ADR 0033 puts every tier on one
shared Postgres with `tenant_id` as the isolation boundary. What was missing is
the thing that mints a tenant: customers had no way to get an account. The
dashboard had exactly one way in — the operator password from ADR 0022 — and
every control-plane query was hard-coded to `DEFAULT_TENANT_ID`.

Stafett also had no way to send email at all, and a customer-facing product
needs one eventually for more than login (billing notices, DLQ alerts).

Two decisions were coupled and are recorded together: how customers log in, and
how we send mail without marrying a provider.

## Decision

**Email is behind a port.** `domain/email.py` defines `EmailSender` (one
`send(EmailMessage)`), `EmailMessage`, address normalisation, and
`EmailDeliveryError`. Adapters live in `adapters/email/`: `ResendEmailSender`
plus three stand-ins (memory for tests, logging for a laptop, and one that
refuses when nothing is configured). Resend is called over its REST API with
the `httpx2` client we already depend on rather than the vendor SDK — one fewer
dependency, and the same pooled-client discipline as callback delivery.
Switching providers is a sibling module and one branch in
`app.build_email_sender`; no route, service, or domain type changes.

The sender identity (`From`, credential) belongs to the adapter, not the
message, so a domain change is never needed to change domains.

**Login is a magic link.** No password for customers.

- `POST /login` with an email mints `stl_` + 32 bytes of urlsafe randomness and
  mails a link. Only the SHA-256 digest is stored, exactly like an API token
  (ADR 0022): a leaked table yields nothing redeemable.
- 15-minute TTL, single use. Single use is enforced by
  `UPDATE … WHERE consumed_at IS NULL`, so two simultaneous clicks cannot both
  win.
- One link per address per minute. Anti-nuisance, not anti-abuse.
- The link origin comes from `STAFETT_PUBLIC_BASE_URL`, never from the request:
  a `Host` header is attacker-controlled and this URL carries a credential.
- Redeeming redirects (303) rather than rendering, so the secret leaves the
  address bar and never becomes a `Referer`.

**Sign-up and sign-in are the same act.** An address with no account that
redeems a link gets an `Account` and a freshly minted tenant, right then.
Nothing is created when the link is *requested*, so an unverified address can
never own a tenant. One account owns exactly one tenant; a membership table can
come later without reshaping this.

**Enumeration is closed at the response, not the service.** Throttled, unknown
address, sign-up closed — all three render the identical "check your email"
page. Only an unusable address (malformed) is reported, because that says
nothing about who has an account.

**The tenant lives in the signed session.** `web/routes.current_tenant(request)`
reads it and nothing else — never a query parameter or header. A staff password
session carries no tenant and keeps looking at `DEFAULT_TENANT_ID`, which is
also what the in-memory app and its tests run as.

**The operator password stays** as internal staff access. It works with no email
provider configured, survives a provider outage, and keeps local Compose and the
existing control-plane tests unchanged.

## Consequences

- Two new tables: `stafett_accounts` (unique on email, unique on tenant) and
  `stafett_login_tokens` (unique on digest). Expired tokens are swept
  opportunistically when the next link is issued, so no scheduled job is needed.
- A deployment without `STAFETT_RESEND_API_KEY` + `STAFETT_EMAIL_FROM` +
  `STAFETT_PUBLIC_BASE_URL` has no customer login; the login page says so rather
  than leaving somebody waiting for mail. `STAFETT_EMAIL_LOG_LINKS` is the
  laptop stand-in and is refused alongside a real provider, because it writes a
  live credential to the log.
- A mail scanner that prefetches links burns the token; the person asks for
  another. That is the accepted cost of one-click login. If corporate scanners
  turn out to be a real problem, add a 6-digit code alongside the link — the
  token model already supports it.
- The dashboard's per-tenant emptiness is now real: a new account sees no jobs,
  no schedules, and no tokens, and its API token enqueues into its own tenant.
- Still open: no email-change or account-deletion flow (GDPR erasure is manual
  for now), no team members, no per-IP rate limit on link requests, and bounce
  and complaint webhooks from Resend are not consumed.
