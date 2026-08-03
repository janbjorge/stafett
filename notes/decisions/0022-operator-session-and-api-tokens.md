# 0022 — Operator Session and API Tokens

**Status:** accepted (2026-08-03)

## Context

ADR 0004 deferred API auth, and the roadmap listed it as required before any
internet exposure. The control plane forces the issue: it can revoke credentials
and replay traffic, so it cannot be unauthenticated. And a Tokens screen that
manages credentials authorizing nothing would be theatre.

Two audiences need different mechanisms: a human operator in a browser, and a
machine calling `POST /enqueue`.

AGENTS.md forbids inventing crypto, which rules out a hand-rolled signed cookie.

## Decision

**Operator session (browser).**

- Starlette `SessionMiddleware` (itsdangerous) for the signed cookie. Framework
  implementation, not ours.
- Password from `STAFETT_OPERATOR_PASSWORD`, compared with
  `secrets.compare_digest`. **No default password**: unset means nobody can log
  in. A shipped default on an internet-facing dashboard is worse than a disabled
  dashboard.
- `STAFETT_SESSION_SECRET` signs the cookie. Config **rejects an operator
  password without it**, because a per-process fallback would break sessions
  across gunicorn workers.
- CSRF token in the session, hidden `name="csrf"` field, validated on every POST,
  and **rotated on login** so a pre-login token cannot be replayed.
- 12-hour session lifetime; authenticated pages are `cache-control: no-store`.
  `?next=` is restricted to same-site paths to prevent an open redirect.

**API tokens (machines).**

- Secret is `stf_` + 32 bytes of urlsafe randomness, shown **exactly once** at
  creation. Only a SHA-256 digest is stored, so a leaked table yields nothing
  replayable. A short display prefix is retained for a recognisable masked form.
- Revocable; `last_used_at` stamped on authentication.
- Token creation **renders** its response rather than redirecting. A redirect
  would discard the secret, which exists only in that response.

**Enforcement is a composition-root decision, not a route-level one.** The
`require_api_token` flag is on for every Postgres deployment (set by
`production_lifespan`) and off for the fully in-memory `create_app()` used by
tests and local demos.

## Consequences

- `POST /enqueue` and `GET /jobs/{id}` require `Authorization: Bearer stf_…` in
  any real deployment. This is a **behaviour change to the public API**, made
  deliberately: the alternative was an open write endpoint on the internet.
- The in-memory app stays usable with zero configuration, which keeps the
  existing enqueue tests meaningful and the demo path frictionless. The tradeoff
  is that "is auth on?" is answered at the composition root, so it is set
  explicitly in both places rather than inferred.
- Revocation takes effect on the next request; there is no session or token cache
  to invalidate.
- Still open: rate limits, and the SSRF/private-IP blocklist on `callback_url`.
  Authentication does not close those.
