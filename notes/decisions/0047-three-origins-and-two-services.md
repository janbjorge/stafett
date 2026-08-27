# 0047: Three origins, two services

**Status:** accepted (2026-08-27)
**Partially supersedes:** ADR 0018 (its "one deployable" clause and the `/app`
path prefix it introduced)

## Context

One FastAPI app served everything on one origin: the marketing site at `/`, the
control plane under `/app/*`, and the job API at `/enqueue` and `/jobs/{id}`.
That was the right shape while there was one Machine and no customers, and it is
the wrong shape now, for three reasons.

The surfaces have nothing in common but the process. The site is anonymous,
cacheable, and read-only. The control plane is cookie-authenticated, tenant
scoped, and the most valuable thing to attack. The API is bearer-authenticated
and the one that has to stay up. Sharing an origin means they share a rate-limit
budget, a CSP, a cookie jar, and a blast radius.

`create_site_app()` already existed as a public-only app with no control plane,
wired to no process — half of this split was built and unused. ADR 0024 already
named `api.stafett.dev` as the API host, and the runbook already carried the
`fly certs` recipe for it. The decision below finishes both.

`/app` as a path prefix was always a stand-in for a hostname. Once the control
plane has its own host, `app.stafett.dev/app/jobs` is redundant.

## Decision

1. **Three origins.** `stafett.dev` serves the landing page, about, pricing, the
   legal pages, `/docs`, and `llms.txt`. `app.stafett.dev` serves the control
   plane at its **root**: `/`, `/jobs`, `/dlq`, `/tokens`, `/profile`, `/login`,
   `/login/verify`, `/logout`, `/events/jobs`. `api.stafett.dev` serves
   `/enqueue`, `/jobs/{id}`, `/health`, `/openapi.json`, and `/api-docs`.

2. **The `/app` prefix is gone.** Every control-plane route drops it. The
   subdomain carries that meaning now, and two ways of saying the same thing is
   one too many.

3. **Two deployables.** The **web** service serves the site and the control
   plane from one process, choosing between them on the `Host` header
   (`adapters/web/hosts.HostRouter`). The **api** service serves the job API and
   runs the delivery worker. Host dispatch is the only place a `Host` header
   changes behaviour; it selects between apps we built and never constructs a
   URL, so the "never trust Host" property the login flow depends on is intact.

4. **The lifespan belongs to one child.** The host router forwards the lifespan
   protocol to the control plane alone. The site registers no startup handlers,
   so multiplexing the protocol across children would buy nothing and add a
   second way for boot to fail. `tests/test_hosts.py` pins both halves of that.

5. **Sessions are per-origin, and the site has none.** The cookie keeps its
   `__Host-` prefix, so it carries no `Domain` and cannot be shared across
   siblings. The public site drops `SessionMiddleware` entirely: every route
   there renders without a CSRF token, so there was nothing to read, and
   `stafett.dev` now issues no `Set-Cookie` at all. Session *reads* go through
   `session.read_session`, which returns an empty mapping where there is no
   middleware; writes still require it.

6. **The explorer follows the schema.** `/api-docs` moves to the API origin,
   because the vendored Swagger bundle fetches `/openapi.json` relative to
   itself and only that origin publishes it.

7. **One origin setting per host.** `STAFETT_PUBLIC_BASE_URL` is replaced by
   `STAFETT_APP_BASE_URL` (login-link origin, cookie `Secure` derivation, host
   match), `STAFETT_SITE_BASE_URL`, and `STAFETT_API_BASE_URL`. Site falls back
   to app and api falls back to site, so a single-origin development stack still
   works. A clean rename with no deprecated alias: this is pre-alpha with one
   preview deployment.

8. **The preview stays on one Machine.** All three hostnames point at the
   existing `stafett` app until Postgres lands, with the in-memory API in the
   same process. Two Machines cannot share in-process state, so a token minted
   in the dashboard would not authenticate against a separate API.
   `deploy/fly.api.toml` ships ready but undeployed.

## Consequences

Composition changed shape. `create_app()` is gone; `build_services()` produces a
`Services` value and `create_control_app` / `create_api_app` / `create_site_app`
consume it. `production_lifespan` became `open_production_services()` plus one
thin lifespan per service. That is what makes the two deployables buildable from
one wiring path rather than two that drift.

Each service holds its own pool and its own `LISTEN` connection, because both
stream job changes and a listener cannot be shared across processes. Budget for
two, not one.

A page that links to another origin has to build an absolute URL. The template
globals `site_url()`, `app_url()`, and `api_url()` do that; a root-relative link
across origins is now a bug that shows up as a 404 on the wrong host.
`llms.txt` uses them, and `tests/test_llms_txt.py` checks each origin's links
against the app that actually answers it.

There is no cross-origin traffic to allow: no CORS middleware exists, and none
is needed. `form-action 'self'` and `connect-src 'self'` stay as they are, which
means any future cross-origin form post or fetch is refused by default rather
than by oversight.

Local development runs one service per port (8000 site, 8001 app, 8002 api)
rather than one process on 8000. `*.localhost` is resolved by some browsers but
not by curl or the test suite, and an `/etc/hosts` entry is not something a
clone should need. The host router is covered by unit tests instead.

Stale after this: `notes/decisions/0018` (the "one deployable" and `/app`
clauses), and any note that describes the control plane as living under a path.
