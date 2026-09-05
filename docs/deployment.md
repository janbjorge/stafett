# Fly.io deployment

This is the operator runbook for Stafett's Fly deployment. It is not linked
from the public docs.

Do not expose the service publicly until URL egress blocks private and
unsafe destinations and API rate limits are in place.

## Origins and services

Stafett answers on three hostnames (ADR 0047):

| Host | Serves |
| --- | --- |
| `stafett.dev` | landing, about, pricing, legal, `/docs`, `llms.txt` |
| `app.stafett.dev` | control plane at the root: `/`, `/jobs`, `/dlq`, `/tokens`, `/profile`, `/login` |
| `api.stafett.dev` | `/enqueue`, `/jobs/{id}`, `/health`, `/openapi.json`, `/api-docs` |

They are two deployables. The **web** service (`deploy/fly.toml`, Fly app
`stafett`) serves the site and the control plane from one process, choosing
between them on the `Host` header. The **api** service (`deploy/fly.api.toml`,
Fly app `stafett-api`) serves the job API and runs the delivery worker.

`www.stafett.dev` holds a certificate but has no entry of its own, so it reaches
the public site by falling through — the same path as `*.fly.dev`, a raw Machine
address, and Fly's health probe.

Each origin serves its own `/robots.txt`. The site allows crawling; the control
plane and the API refuse it. A robots file governs only the host that served it,
so all three are needed.

The session cookie is `__Host-` prefixed, so it carries no `Domain` and cannot
cross between these origins. That is the point: `stafett.dev` issues no cookie
at all, and only `app.stafett.dev` can read or write a session.

## Current in-memory preview deployment

The current Fly app runs `stafett.app:memory_web_app`, and **all three hostnames
point at it**. Two Machines cannot share in-process state — a token minted in
the dashboard has to be the same object the API authenticates against — so the
API stays in this process until Postgres exists. `deploy/fly.api.toml` ships
ready but undeployed.

There is no Postgres and no delivery worker.

Consequences of that shape:

- A deploy, restart, or idle period wipes jobs and API tokens. `fly.toml` asks
  for `suspend`, which would preserve memory across idle, but Fly has been
  falling back to a full stop — don't count on state surviving a quiet period.
- Enqueued jobs are visible in the dashboard but are not delivered.
- `/enqueue` requires a bearer token created in the control plane.

It runs one `shared-cpu-1x` Machine with 256 MB RAM and 256 MB swap. Fly Proxy
stops the Machine when idle and starts it on the next request; expect a cold
start after idle periods.

```bash
fly apps create stafett --org personal
fly secrets set --app stafett \
  STAFETT_SIGNING_SECRET='whsec_…' \
  STAFETT_OPERATOR_PASSWORD='…' \
  STAFETT_SESSION_SECRET='…'
fly config validate --config deploy/fly.toml
fly deploy --config deploy/fly.toml --ha=false
curl https://stafett.dev/health
curl https://app.stafett.dev/health
```

The three origins are set in `[env]` in `deploy/fly.toml`, not as secrets: they
are public hostnames, and the host router needs them to route at all.

`--ha=false` prevents Fly's first deploy from creating a second Machine.
`STAFETT_DATABASE_URL` is set in `fly.toml` to a dummy value the in-memory apps
never open.

## Future relay deployment

Two Fly apps, one image.

`stafett` (web), one process group:

- `web`: Gunicorn/FastAPI serving `stafett.dev` and `app.stafett.dev`, including
  the dashboard SSE listener

`stafett-api`, two process groups (`deploy/fly.api.toml`):

- `api`: Gunicorn/FastAPI on port 8000 serving `api.stafett.dev`
- `worker`: pgqueuer delivery worker

A release command on the api app applies `backend/migrations/` before either of
its process groups rolls out (`python -m stafett.adapters.persistence.schema`).
That covers pgqueuer's schema too — it is vendored into the migration — so there
is no separate `pgq install` step, and re-running it is a no-op once recorded.

Both HTTP process groups scale to zero when idle (`min_machines_running = 0`)
with `auto_stop_machines = "suspend"`, which asks for a memory snapshot so a
resume skips booting the interpreter. Fly falls back to a full stop when it
cannot snapshot, and on the preview app it consistently does, so budget for a
full cold start of roughly five to seven seconds after a quiet period.

While the machine is waking, Fly Proxy holds the request rather than failing it,
and logs `waiting for machine to be reachable on 0.0.0.0:8000`. The health
checker is less patient and logs one failed check per wake before the app binds.
Both lines are normal for a scale-to-zero app. The dashboard reads them as
`Proxy is having trouble reaching app` and Fly Doctor blames the application
port — check `Listening at: http://0.0.0.0:8000` in the same log before
believing it.

The **worker** is the exception, and deliberately so: it has no `http_service`,
so nothing auto-stops it and nothing would auto-start it either. It owns the
delivery loop and its own `LISTEN` connection, and it has to keep running even
when no HTTP traffic reaches either app — a suspended worker delivers nothing.
Keep its machine count at 1.

The web and api services each own a Postgres `LISTEN` connection as well,
because both stream job changes and a listener cannot be shared across
processes.

At the cutover, drop `STAFETT_API_BASE_URL` from `deploy/fly.toml`'s `[env]` so
the web service stops answering for that host, move the `api.stafett.dev`
certificate to `stafett-api`, and add a second `flyctl deploy` step to
`.github/workflows/ci.yml`.

## 1. Choose the app name

`deploy/fly.toml` currently uses `stafett`. Fly app names are globally unique.
If that name is not available to the intended organization, change the `app`
field before continuing.

Create the app without deploying:

```bash
fly apps create stafett --org YOUR_ORG
```

Run commands from the repository root. Commands that read the app
configuration use `--config deploy/fly.toml`; account-level commands target the
app explicitly with `--app stafett`.

## 2. Create and attach Managed Postgres

Create a Managed Postgres cluster in `ams` (Amsterdam; cheapest EU Machine
region alongside Stockholm), either in the Fly dashboard or with:

```bash
fly mpg create
```

Attach its pooled URL as the primary application DSN:

```bash
fly mpg attach YOUR_CLUSTER_ID \
  --app stafett \
  --variable-name STAFETT_DATABASE_URL
```

Managed Postgres exposes two URLs:

- pooled: `...@pgbouncer.CLUSTER.flympg.net/...`
- direct: `...@direct.CLUSTER.flympg.net/...`

Set the direct URL separately:

```bash
fly secrets set --stage --app stafett \
  STAFETT_LISTENER_DATABASE_URL='postgresql://...@direct.CLUSTER.flympg.net/fly-db'
```

This split is mandatory. PgBouncer transaction pooling does not support
`LISTEN/NOTIFY`; the worker and dashboard listener use
`STAFETT_LISTENER_DATABASE_URL`. The release migration also uses the direct URL.

## 3. Set application secrets

Generate independent values. Do not commit them or reuse the development
values from `docker-compose.yml`.

```bash
fly secrets set --stage --app stafett \
  STAFETT_SIGNING_SECRET='whsec_BASE64_SECRET' \
  STAFETT_OPERATOR_PASSWORD='LONG_RANDOM_PASSWORD' \
  STAFETT_SESSION_SECRET='LONG_RANDOM_SESSION_SECRET' \
  STAFETT_RESEND_API_KEY='re_…' \
  STAFETT_EMAIL_FROM='Stafett <login@stafett.dev>'
```

- `STAFETT_SIGNING_SECRET` signs outbound callbacks.
- `STAFETT_OPERATOR_PASSWORD` protects the control plane for staff. Customers do
  not use it; they sign in with an emailed link (ADR 0037).
- `STAFETT_SESSION_SECRET` signs dashboard sessions and must be identical on
  every app Machine.
- `STAFETT_RESEND_API_KEY` and `STAFETT_EMAIL_FROM` enable customer login. The
  `From` domain must be verified in the Resend account first, or every send
  fails with a 403 and the login page reports that it could not send.
- `STAFETT_APP_BASE_URL` is the origin login links point at. It is read from
  configuration rather than the request, so a spoofed `Host` header cannot
  redirect a credential-bearing link elsewhere. Without it, email login stays
  off even with a working API key. It lives in `[env]` alongside
  `STAFETT_SITE_BASE_URL` and `STAFETT_API_BASE_URL`; see
  [configuration.md](configuration.md).

Sign-up is open by default: any address that redeems a link gets an account and
a freshly minted tenant. Set `STAFETT_SIGNUP_ENABLED=false` to keep login
working for existing accounts only.

### Session and rate-limit settings (ADR 0042)

- Every configured origin must be `https://` outside loopback. Config refuses a
  plaintext one: the login link it builds is a credential.
- The session cookie is `Secure` and named `__Host-stafett_session` whenever
  `STAFETT_APP_BASE_URL` is https. Override with `STAFETT_SESSION_COOKIE_SECURE` only for a
  proxy that terminates TLS somewhere this process cannot observe.
- `STAFETT_CLIENT_IP_HEADER` names the header carrying the real client address,
  used for login rate limits. Set it to `Fly-Client-IP` on Fly. Leave it unset
  anywhere the app is reachable directly — a header any client can send would
  let an attacker reset their own counter.
- Sessions expire after 30 minutes idle and 12 hours absolute, and logging out
  invalidates every session that account has open. Both are enforced
  server-side, so they hold across Machines.
- Login rate limits live in Postgres and **fail closed**: while the database is
  unreachable, nobody can log in, including staff. That is deliberate.

Confirm all required names exist without printing their values:

```bash
fly secrets list --app stafett
```

## 4. Validate and deploy

```bash
fly config validate --config deploy/fly.toml
fly deploy --config deploy/fly.toml
fly scale count 1 --app stafett --process-group web

fly apps create stafett-api --org YOUR_ORG
fly config validate --config deploy/fly.api.toml
fly deploy --config deploy/fly.api.toml
fly scale count 1 --app stafett-api --process-group api
fly scale count 1 --app stafett-api --process-group worker
```

Both builds run from the repository root with `deploy/Dockerfile`. A failed
release command stops the api deployment before the api or worker is updated.

`stafett-api` needs its own copy of the database URLs and
`STAFETT_SIGNING_SECRET`. It does **not** need `STAFETT_OPERATOR_PASSWORD` or
`STAFETT_SESSION_SECRET`: it issues no session.

Check every process group:

```bash
fly status --app stafett && fly status --app stafett-api
fly logs --app stafett
curl https://stafett.fly.dev/health
curl https://stafett-api.fly.dev/health
```

`/enqueue` must reject requests without a bearer token on this Postgres-backed
deployment.

## 5. Add the remaining hostnames

`stafett.dev` is already attached. Add the other two to the same app while the
preview serves all three:

```bash
for host in app.stafett.dev api.stafett.dev; do
  fly certs add "$host" --app stafett
  fly certs setup "$host" --app stafett
done
```

Add exactly the DNS records Fly reports, then verify:

```bash
fly certs check app.stafett.dev --app stafett
curl -sI https://app.stafett.dev/ | head -1   # 303 to /login
curl https://api.stafett.dev/health
```

`api.stafett.dev` moves to the `stafett-api` app at the Postgres cutover;
`fly certs add api.stafett.dev --app stafett-api` and remove it from `stafett`
in the same window.

Fly Proxy terminates TLS and `force_https` redirects plaintext HTTP.

## Operations

Deploy:

```bash
fly deploy --config deploy/fly.toml --ha=false
fly deploy --config deploy/fly.api.toml --ha=false
```

Restart or inspect one process group:

```bash
fly machine list --app stafett
fly logs --app stafett
```

Never replace `STAFETT_LISTENER_DATABASE_URL` with the pooled URL. If live
dashboard updates stop or queued jobs no longer wake promptly, verify that its
hostname still begins with `direct.` before investigating application code.

## Image and Machine notes

The image is a multi-stage uv build: deps layer-cached, runtime copies only the
venv, package source, migrations, and `docs/`. `.dockerignore` keeps tests,
notes, examples, and local caches out of the build context.

The public-site Machine gets 256 MB RAM plus 256 MB swap as a spike cushion.
If swap is used steadily, scale memory instead. Gunicorn's
`--graceful-timeout 25` sits under Fly's 30 s `kill_timeout`.

When the relay is enabled, keep a single gunicorn worker initially. Extra
workers multiply LISTEN connections and must share one
`STAFETT_SESSION_SECRET`; raise workers only after measuring need. The delivery
worker process group has no HTTP port, so it cannot use a Fly HTTP health check.

The web service's health check is unauthenticated `/health`, which every app
serves, and it arrives on a host the router does not recognise. That is why the
router falls through to the public site rather than 404ing an unknown host.
