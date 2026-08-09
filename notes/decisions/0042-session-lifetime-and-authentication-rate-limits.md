# 0042: Session Lifetime, Revocation, and Authentication Rate Limits

**Status:** accepted (2026-08-09)

## Context

ADR 0022 chose a signed cookie for the operator session, on the grounds that
Stafett never invents crypto and Starlette's `SessionMiddleware` is a framework
implementation. ADR 0037 extended it to customer accounts and put the tenant in
that cookie, which made it the tenant boundary as well as the login.

A signed cookie is self-contained: the browser holds it and we only verify it.
That buys statelessness and costs three things the OWASP review (ADR 0041)
asked for:

- the cookie was never marked `Secure`, so it could travel in plaintext;
- there was no idle timeout, and no server-side enforcement of the absolute one;
- `logout` cleared the browser's copy, and nothing else — a cookie already
  copied elsewhere kept working for its full twelve hours.

Separately, nothing limited guessing. The operator password — one string
protecting a dashboard that can revoke credentials and replay traffic — could be
guessed as fast as HTTP allows.

## Decision

### Cookie policy

`Secure` and the `__Host-` name prefix, derived from `STAFETT_PUBLIC_BASE_URL`
unless `STAFETT_SESSION_COOKIE_SECURE` overrides it. Deriving rather than
defaulting to on: a `Secure` cookie on a plain-HTTP dev origin is never returned
by the browser, which reads as a broken login rather than a misconfiguration.

`__Host-` is a browser-enforced contract — Secure, `Path=/`, no `Domain` — which
stops a sibling subdomain, or anything that ever speaks plain HTTP for this
host, from writing a session cookie we would then trust. Starlette already sets
the path and omits the domain, so the prefix costs only the name.

`SameSite=Lax`, not `Strict`: see ADR 0041's deviations.

`STAFETT_PUBLIC_BASE_URL` must be `https://` unless the host is loopback. A
login link is a credential and does not travel in the clear.

### Session lifetime

Two claims in the session — `iat` (issued) and `seen` (last used, rewritten at
most once a minute) — and two clocks:

- **idle: 30 minutes.** The strict end of the sheet's low-risk range, because
  this dashboard can revoke API tokens and replay traffic.
- **absolute: 12 hours,** matching the cookie's own max-age so the two cannot
  disagree, and enforced server-side because a cookie lifetime is a request the
  browser is free to ignore.

An SSE stream does not refresh `seen`: it stays open for hours untouched, and
letting it count as activity would mean an open tab never times out.

### Revocation without a session store

`stafett_accounts.sessions_valid_from`, stamped by logout. A session whose `iat`
is at or before that instant is refused — **`<=`, not `<`**, because the claim
has one-second resolution and a session minted in the same second as the sign-out
is exactly the one that matters when somebody signs out because they think they
were phished.

Cost: one lookup on the existing unique `(tenant_id)` index, on a table with one
row per account, per authenticated dashboard request. The overview page already
fans out four reads; a fifth primary-key lookup is noise. If it ever shows up,
the escape hatch is a `revalidate_after` claim capping the check to once a
minute and bounding the revocation window to the same minute.

A staff password session has no account behind it and is governed by the two
clocks alone.

### Enforcement point

`SessionFreshnessMiddleware`, added *inside* `SessionMiddleware` so it sees the
decoded session. It does not reject: it **empties** the session, which is the
state every existing guard already handles — `is_authenticated` goes false,
`_require_operator` bounces to the login form, `current_tenant` falls back.
No handler changes, and no handler can forget a check it never makes.

### Rate limits

`stafett_auth_attempts`, in Postgres rather than in a process, because gunicorn
runs several workers: a per-process budget is really `workers × budget` and it
resets on every deploy — which is to say, whenever an attacker's traffic prompts
one.

Three scopes, keyed on the client address, counting **failures** so a successful
login clears the counter:

| scope | budget | guards |
| --- | --- | --- |
| `password` | 10 / 15 min | the operator password |
| `link_request` | 10 / hour | mailing links to arbitrary addresses |
| `link_verify` | 30 / 15 min | guessing a link secret |

The subject is stored as a SHA-256 digest. An IP is personal data and an email
address is what the token sweep exists to remove; a counter has no business
holding either, and a fixed-width column indexes better anyway.

The client address comes from `request.client.host` unless
`STAFETT_CLIENT_IP_HEADER` names a header to trust (`Fly-Client-IP` on Fly).
`X-Forwarded-For` is never read unasked: any client can send it, and an
unconditional read is how a limiter becomes decoration.

**Fail closed.** If the ledger is unreachable, login is refused. A limiter that
fails open is not a limiter, and an unreachable database is precisely when an
attacker would like the counting to stop. The cost is that staff cannot use the
password path during a database outage — accepted, and pinned by a test so it is
not "fixed" later.

Throttled responses reuse the existing neutral pages, so a limit is not an
enumeration oracle either.

### Executable invariants

`tests/test_security_invariants.py` fails the build when:

- a mutating dashboard route does not validate CSRF;
- a control-plane route does not require an operator session, and is not in
  `ANONYMOUS_BY_DESIGN` with a reason;
- a query that takes a `tenant_id` does not filter on it;
- a query touches a tenant-scoped table without a tenant and without an entry in
  `UNSCOPED_BY_DESIGN`;
- a handler builds a `TenantId` from anything but `session_tenant`.

Both allow-lists are asserted to still resolve to real routes and real methods,
so an entry cannot rot into a silent pass. The collector itself is asserted
non-empty, so a broken parser cannot make every guard vacuous.

## Consequences

- **Everyone is logged out once**, when the cookie is renamed to `__Host-`.
- The four files that decide who is logged in, and as whom, are held at 100%
  line and branch coverage in CI (`auth-coverage` job). It runs without the
  Postgres suites because coverage tracing segfaults under testcontainers on
  3.14; the Postgres adapters are proved by behaviour in `test_*_pg.py` instead.
- Logout now writes to the database. It was previously a pure cookie operation,
  so a logout during an outage now fails rather than silently doing nothing —
  the right failure, but a new one.
- Sign-out is all-or-nothing per account. There is no session list and no
  "sign out my other devices" screen; the sheet suggests one, and it needs a
  session inventory this design deliberately does not keep.
- Consumed login tokens are now deleted by the sweep, so a redeemed link stops
  holding an email address (GDPR housekeeping, `notes/gdpr.md`).
- `stafett_accounts.email` gained `CHECK (email = lower(email))`, so uniqueness
  no longer depends on one Python call site remembering to fold case.
- Still open: no per-account view of active sessions, no alert on a login from a
  new address, and the attempt ledger is swept opportunistically rather than on
  a schedule — a deployment that stops seeing failed logins also stops sweeping.
