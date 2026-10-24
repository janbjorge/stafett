# Configuration

Every setting is an environment variable prefixed `STAFETT_`. Unknown `STAFETT_*`
variables are ignored, so a typo is silent — check the name against this page
rather than assuming a value took effect.

## Origins

Stafett answers on three hostnames (ADR 0008), and each one is configured
separately because they are not interchangeable: one carries a session, one
carries bearer tokens, and one carries neither.

| Variable | Serves | Falls back to |
| --- | --- | --- |
| `STAFETT_APP_BASE_URL` | Control plane, e.g. `https://app.stafett.dev` | nothing |
| `STAFETT_SITE_BASE_URL` | Public site and prose docs, e.g. `https://stafett.dev` | `STAFETT_APP_BASE_URL` |
| `STAFETT_API_BASE_URL` | Job API and OpenAPI schema, e.g. `https://api.stafett.dev` | `STAFETT_SITE_BASE_URL` |

Each must be an absolute `http(s)` URL. Plaintext `http://` is refused outside
loopback: these origins carry credentials, and a login link is one. A trailing
slash is stripped.

They do three jobs:

- The login link points at `STAFETT_APP_BASE_URL`. It comes from configuration
  and never from the request, so a spoofed `Host` header cannot redirect a
  credential-bearing link elsewhere. Without it, email login stays off even with
  a working API key.
- The session cookie is `Secure` — and therefore named
  `__Host-stafett_session` — whenever `STAFETT_APP_BASE_URL` is https. Override
  with `STAFETT_SESSION_COOKIE_SECURE` only for a proxy that terminates TLS
  somewhere this process cannot observe.
- A page that links to another origin builds an absolute URL from these. The
  site's "Control plane" button and the API links in `llms.txt` are the visible
  ones.

The web service also uses them to decide which app answers a request: it matches
the incoming `Host` against these hostnames and falls through to the public site
for anything else, so a Fly health probe or a `*.fly.dev` name still lands
somewhere sane.

## Database

| Variable | Meaning |
| --- | --- |
| `STAFETT_DATABASE_URL` | Primary connection: enqueue, status, dashboard queries. Required. |
| `STAFETT_LISTENER_DATABASE_URL` | `LISTEN/NOTIFY` connection. **Must be direct, not pooled** — pgbouncer transaction pooling breaks listeners. Defaults to the primary URL, which is only right on an unpooled single node. |

## Secrets

| Variable | Meaning |
| --- | --- |
| `STAFETT_SIGNING_SECRET` | HMAC key for outbound callbacks (Standard Webhooks). Required. |
| `STAFETT_SESSION_SECRET` | Signs the session cookie. Must be byte-identical on every control-plane process, or gunicorn workers reject each other's cookies. Required whenever the operator password is set. |
| `STAFETT_OPERATOR_PASSWORD` | Staff access to the control plane. Unset means nobody can log in with a password; there is deliberately no default. |

## Login and email

| Variable | Default | Meaning |
| --- | --- | --- |
| `STAFETT_RESEND_API_KEY` | unset | Enables emailed login links. Unset means magic-link login is off and the login page says so. |
| `STAFETT_EMAIL_FROM` | unset | Verified sender identity, e.g. `Stafett <login@stafett.dev>`. Required alongside the API key; Resend refuses an unverified domain. |
| `STAFETT_EMAIL_LOG_LINKS` | `false` | Development stand-in: write the link to the log instead of sending it. Writes a live credential to a log, so it is refused whenever a provider is configured. |
| `STAFETT_LOGIN_LINK_TTL_MINUTES` | `15` | Link lifetime, 1–1440. |
| `STAFETT_SIGNUP_ENABLED` | `true` | Open self-serve sign-up. Off leaves login working for existing accounts only. |
| `STAFETT_CLIENT_IP_HEADER` | unset | Header naming the real client address, for login rate limits. Set it **only** where a proxy you control rewrites it on every request — any client can send `X-Forwarded-For`. On Fly the value is `Fly-Client-IP`. |
| `STAFETT_SESSION_COOKIE_SECURE` | derived | Force the cookie's `Secure` flag. See Origins above. |

## Limits and delivery

| Variable | Default | Meaning |
| --- | --- | --- |
| `STAFETT_ENQUEUE_RATE_PER_MINUTE` | `60` | Per-tenant admission control on `POST /enqueue`. |
| `STAFETT_MAX_ACTIVE_JOBS_PER_TENANT` | `1000` | Per-tenant backlog cap. |
| `STAFETT_MAX_DELIVERY_ATTEMPTS` | `5` | Attempts before a job is dead-lettered. |
| `STAFETT_RETRY_INITIAL_DELAY_SECONDS` | `1.0` | First backoff step. |
| `STAFETT_RETRY_MAX_DELAY_SECONDS` | `300.0` | Backoff ceiling. Must be ≥ the initial delay. |
| `STAFETT_RETRY_BACKOFF_MULTIPLIER` | `2.0` | Growth factor, > 1. |
| `STAFETT_DELIVERY_TIMEOUT_SECONDS` | `30.0` | Whole-request bound on one callback. |
| `STAFETT_DELIVERY_CONNECT_TIMEOUT_SECONDS` | `5.0` | Separate, shorter bound: a host that never completes a handshake is dead, not slow. |

## Presentation

| Variable | Default | Meaning |
| --- | --- | --- |
| `STAFETT_DASHBOARD_PAGE_SIZE` | `25` | Rows per page in the ledger and the DLQ, 1–200. |
| `STAFETT_DOCS_DIR` | repository layout | Where the Markdown docs live. A container image has to say where it copied them. |

## Observability

Logfire is off unless `LOGFIRE_TOKEN` is set (ADR 0008). It is one-way and
carries no customer data; endpoint arguments are dropped wholesale and
`/login/verify` is excluded, because a login link is a credential.
