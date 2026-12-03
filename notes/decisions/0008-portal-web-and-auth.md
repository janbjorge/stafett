# 0008: Portal web, authentication, and telemetry

**Status:** accepted (2026-10-24)

**Superseded 2026-12-03:** the portal and the stafett.dev site are deleted
(jb). Their code is at `0df3aad`. A future portal starts from this record.

**Replaces (old numbering):** ADR 0018 (server-rendered control plane), ADR 0020 (live
updates via LISTEN/NOTIFY), ADR 0022 (operator session and API tokens), ADR
0023 (Inter from Google Fonts), ADR 0025 (self-hosted OpenAPI explorer and
asset caching), ADR 0037 (passwordless login and the email port), ADR 0041
(OWASP cheat sheets are normative), ADR 0042 (session lifetime and auth rate
limits), ADR 0044 (observability via Logfire), ADR 0047 (three origins, two
services), ADR 0048 (live regions do not animate). Read them at `a576927`.

## Context

The portal at stafett.dev is the only part of Stafett we host. It does
registration, license keys, usage insight, and a staff overview. It receives
usage reports from workers. It holds no jobs, no payloads, and no enqueue API.

The hosted control plane's rules for rendering, sessions, login, and
telemetry still fit the portal. Its job dashboard, SSE change feed, API
tokens, and OpenAPI explorer are gone. This ADR keeps what the portal uses.

## Decision

**Rendering**

1. **Server-rendered Jinja2 plus vendored htmx.** No npm, no bundler, no
   build step. Templates and static files live inside the portal package.
2. **Strict CSP:** `default-src 'self'`, `frame-ancestors 'none'`, no
   `unsafe-inline`. `style-src` covers style attributes too, so dynamic
   sizing uses CSS classes. Usage charts are server-rendered SVG, whose
   presentation attributes are not inline styles.
3. **One off-origin exception:** the Inter webfont from Google Fonts.
   `style-src` adds `https://fonts.googleapis.com` and `font-src` adds
   `https://fonts.gstatic.com`, nothing else. No CDN script, ever. Widening
   the policy needs an ADR.
4. **Caching is honest.** Static URLs carry a content hash and are served
   `immutable`. Rendered HTML defaults to `Cache-Control: no-store`. htmx's
   injected indicator styles are off (`includeIndicatorStyles: false`).

**Origins**

5. **Two origins, one deployable.** `stafett.dev` serves the site and docs;
   `app.stafett.dev` serves the portal. Usage reporting is deferred, so
   there is no API origin. One process dispatches on `Host` through
   `hosts.py`, which only selects between apps and never builds a URL.
6. **Each origin keeps to itself.** The session cookie is `__Host-` prefixed,
   `Secure`, `HttpOnly`, `SameSite=Lax`. The site and the API run without
   session middleware and never send `Set-Cookie`. Cross-origin links are
   absolute, built from `STAFETT_{SITE,APP,API}_BASE_URL`, never from the
   request.

**Authentication**

7. **The OWASP cheat sheets are normative** for login and sessions:
   Authentication, Session Management, Forgot Password (it governs emailed
   one-time tokens), and IDOR Prevention. A deviation is recorded in this
   ADR, not in code. Recorded deviations: login on link redemption,
   `SameSite=Lax`, no IP or User-Agent binding, no CAPTCHA, no MFA, and a
   state-changing `GET` on `/login/verify`.
8. **Customers log in by magic link.** `stl_` plus 32 random bytes, stored as
   a SHA-256 digest, 15-minute TTL, single use by a conditional `UPDATE`.
   Redemption redirects with 303. Sign-up and sign-in are one act: an account
   and its `CustomerId` are created on first redemption, never on request.
   Every request outcome renders the same page, so it is no enumeration
   oracle.
9. **Email goes through the `EmailSender` port.** Resend is called over
   httpx2, not its SDK. The provider is a branch in the composition root. A
   login link is a live credential: never log it, and take its origin from
   `STAFETT_APP_BASE_URL`, never from the request.
10. **Staff use the operator password session** for the overview. No default
    password: unset means nobody logs in. It is compared with
    `secrets.compare_digest` and needs `STAFETT_SESSION_SECRET`. CSRF tokens
    are validated on every POST and rotated on login. `?next=` accepts
    same-site paths only.
11. **Sessions expire server-side:** 30 minutes idle, 12 hours absolute.
    Logout stamps `sessions_valid_from`, and a session issued at or before it
    is refused.
12. **Auth rate limits live in Postgres and fail closed.** Failures are
    counted per client address with the subject stored as a digest. An
    unreachable ledger refuses login. `X-Forwarded-For` is never read unless
    `STAFETT_CLIENT_IP_HEADER` names a trusted header.
13. **The customer comes from the signed session and nothing else.** Never
    from a query parameter, form field, or header. The usage endpoint takes
    `customer_id` from the verified key's row, never from the body.
14. **Security invariants are executable.** `tests/test_security_invariants.py`
    fails the build when a mutating route skips CSRF, a staff route skips the
    operator check, or a customer-scoped query does not filter on the
    customer. Its allow-lists must resolve to real routes.

**Telemetry**

15. **Logfire is portal-only and off unless `LOGFIRE_TOKEN` is set.** The
    worker ships no third-party telemetry.
16. **Telemetry never carries customer data or credentials.** Endpoint
    arguments are dropped. `/login/verify` is excluded, because its URL holds
    a token. asyncpg is instrumented with parameters off. Never call
    `logfire.instrument_httpx()`. Never run gunicorn with `--preload`, or
    workers start unconfigured.

## Consequences

- One deployable keeps operations small. Splitting the API origin into its
  own service later is a deploy change, not a code change.
- The Google Fonts request shows visitor IPs to Google. The portal is our
  public site, so that is accepted. Self-hosting the OFL woff2 restores
  `default-src 'self'` if it ever matters.
- A mail scanner that prefetches links burns the token. The person asks for
  another. A 6-digit code is the fallback if that becomes common.
- Logout writes to the database, and login fails closed during an outage.
  Both are deliberate.
- The sheets are a review checklist. Only rule 14 is enforced by CI. Re-read
  the sheets when the auth surface changes materially.
