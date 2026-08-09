# 0041: The OWASP Cheat Sheets Are Normative for Authentication

**Status:** accepted (2026-08-09)

## Context

ADR 0037 added passwordless customer login: emailed single-use links, sessions
in a signed cookie, one account per tenant. It was designed from first
principles and reviewed afterwards against the OWASP Cheat Sheet Series, which
found seven real gaps — no `Secure` cookie, no idle timeout, no server-side
logout, no brute-force limit on the operator password, no per-IP limit on link
requests or redemptions, a plaintext link origin accepted, and consumed login
tokens retained indefinitely.

None of those were novel. Each is a known control that a published checklist
would have supplied for free. ADR 0038 already made this argument for the
PostgreSQL wiki's "Don't Do This" list: adopting a maintained list wholesale is
cheaper than re-deriving it per feature, and far cheaper than discovering the
gap in production.

The equivalent list for this surface is the OWASP Cheat Sheet Series
(<https://cheatsheetseries.owasp.org/>).

## Decision

Four cheat sheets are normative for Stafett's authentication and session
surface. New work on that surface is checked against them **before** it lands,
and a deviation needs an entry in this ADR saying why.

1. [Authentication](https://cheatsheetseries.owasp.org/cheatsheets/Authentication_Cheat_Sheet.html)
2. [Session Management](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html)
3. [Forgot Password](https://cheatsheetseries.owasp.org/cheatsheets/Forgot_Password_Cheat_Sheet.html)
   — it is the sheet that governs emailed one-time tokens, which is what a magic
   link is, whatever we call it
4. [IDOR Prevention](https://cheatsheetseries.owasp.org/cheatsheets/Insecure_Direct_Object_Reference_Prevention_Cheat_Sheet.html)
   — the tenant boundary is object-level authorization

### Where Stafett stands, item by item

**Authentication**

- *Generic error messages; no account enumeration.* Every outcome of a link
  request renders the same "check your email" page — unknown address, throttled,
  sign-up closed. Every redemption failure renders one message. Asserted by
  `test_login_flow.py::test_the_sent_page_looks_the_same_for_an_unknown_address`
  and `test_login_negative.py::test_every_redeem_failure_renders_the_same_message`.
- *Rate limiting and lockout.* Per-client budgets on the password, link
  requests, and redemptions (ADR 0042).
- *Log authentication failures.* Password failures, lockouts, link issuance and
  redemption are logged with a masked address (`p***n@example.com`), never a
  secret.
- *Credentials never reflected or logged.* Asserted by
  `test_login_negative.py`.

**Session Management**

- *`Secure`, `HttpOnly`, `SameSite`, `__Host-` prefix.* All four, derived from
  the public origin so a laptop still works (ADR 0042).
- *Renew the session on privilege change.* `log_in` rotates the CSRF token and
  rewrites every claim; the cookie value changes because its contents do.
- *Idle and absolute timeouts, enforced server-side.* 30 minutes and 12 hours,
  in `SessionFreshnessMiddleware`.
- *Invalidate server-side on logout.* `sessions_valid_from` on the account.
- *`Cache-Control: no-store` on authenticated pages.* Already the default for
  every non-static response (`security.py`).

**Forgot Password (emailed tokens)**

- *CSPRNG, long enough to resist brute force.* `secrets.token_urlsafe(32)`.
- *Single use.* `UPDATE … WHERE consumed_at IS NULL`, proved under concurrency
  in `test_accounts_pg.py`.
- *Stored hashed.* SHA-256 digest only.
- *Do not build the URL from the `Host` header.* `STAFETT_PUBLIC_BASE_URL`,
  asserted by `test_login_flow.py::test_the_link_carries_the_configured_origin_not_the_request_host`.
- *HTTPS.* Config refuses a plaintext origin outside loopback.
- *Rate limit token brute-forcing.* The `link_verify` budget.
- *Consistent message for existing and non-existing accounts.* As above.

**IDOR**

- *Scope every query to the authenticated principal.* Every dashboard handler
  resolves the tenant from the signed session and passes it into the query;
  `test_security_invariants.py` fails the build if a query that takes a tenant
  does not filter on it, or if a handler builds a `TenantId` from anything but
  the session.
- *Unguessable ids are defence in depth, not the control.* Job ids are UUIDs and
  tenant ids are minted opaque, and the enforcement is still tested directly:
  `test_tenant_isolation.py` uses tenant A's **real** ids from tenant B's
  session.

## Deviations

Taken deliberately, each with its compensating control.

- **"Don't automatically log the user in" (Forgot Password).** We do. That sheet
  governs password reset, where the emailed link is a step *before*
  authenticating; for magic-link login the redemption **is** the
  authentication, and refusing to log in would leave nowhere to go. Compensated
  by: single use, 15-minute TTL, 32 bytes of entropy, `iat` + revocation, and a
  303 redirect so the secret leaves the address bar.
- **"Ask whether to invalidate existing sessions" (Forgot Password).** Not
  asked. Logging out invalidates all of them, which is the safe default; there
  is no UI to decline it.
- **`SameSite=Strict` preferred; we use `Lax`.** A link opened from a mail
  client is a cross-site top-level navigation, which `Strict` drops — the login
  would appear to fail. `Lax` is the sheet's stated alternative and still blocks
  cross-site POSTs; CSRF tokens cover the rest.
- **"Bind the session to the client IP or User-Agent" (Session Management).**
  Not done. Mobile networks rotate addresses and corporate proxies rotate
  user agents, so the false-logout rate exceeds the benefit given that idle
  expiry and revocation are both in place.
- **Account lockout by username (Authentication).** Customers have no password
  to lock. The operator password is locked per client address rather than per
  account, because there is exactly one account and locking it is a
  denial-of-service handle for anyone who can reach the login form.
- **CAPTCHA after N failures.** Not adopted: no vendor, and it would be the only
  third-party script on a dashboard whose CSP forbids exactly that (ADR 0023).
  The attempt ledger carries the load.
- **MFA.** Not applicable to a passwordless flow whose single factor is control
  of the mailbox. Revisit if Stafett ever holds anything more sensitive than
  delivery metadata.
- **A state-changing `GET`** on `/login/verify`, which the CSRF sheet would
  normally refuse. Unavoidable for a link in an email; mitigated by single use
  and a `Lax` cookie. The known cost is that a mail scanner which prefetches
  links burns the token and the recipient has to request another.

## Consequences

- The sheets are a review checklist, not a CI check. What *is* enforced
  mechanically is narrower and lives in `test_security_invariants.py`.
- A magic link necessarily puts a credential in a URL, so it appears in access
  logs at every hop. That is inherent, not a defect, and is why the token is
  single-use and short-lived. Stafett's own logs never add a second copy —
  asserted by `test_login_negative.py::test_stafett_never_logs_a_presented_link_secret`.
- The list is versioned upstream and we are not. Re-read it when the
  authentication surface changes materially; there is no automation that will
  tell us it moved.
- Two entries are bets rather than descriptions: MFA and CAPTCHA. Both become
  live questions if the free tier opens to unauthenticated sign-up at volume.
