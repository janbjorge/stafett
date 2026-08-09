# Fly.io deployment

This is the operator runbook for Stafett's Fly deployment. It is not linked
from the public docs.

Do not expose the service publicly until URL egress blocks private and
unsafe destinations and API rate limits are in place.

## Current in-memory preview deployment

The current Fly app runs `stafett.app:memory_app`: landing, about, public docs,
the control plane at `/app`, OpenAPI at `/api-docs`, and the job API — all
backed by in-process memory. There is no Postgres and no delivery worker.

Consequences of that shape:

- Auto-stop or restart wipes jobs and API tokens.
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
```

`--ha=false` prevents Fly's first deploy from creating a second Machine.
`STAFETT_DATABASE_URL` is set in `fly.toml` to a dummy value that `memory_app`
never opens.

## Future relay deployment

One Fly app uses one image and two process groups:

- `app`: Gunicorn/FastAPI on port 8000, including the dashboard SSE listener
- `worker`: pgqueuer delivery worker

A release command applies `backend/migrations/` before either process group
rolls out (`python -m stafett.adapters.persistence.schema`). That covers
pgqueuer's schema too — it is vendored into the migration — so there is no
separate `pgq install` step, and re-running it is a no-op once recorded.

Both process groups stay running. The API owns a Postgres `LISTEN` connection,
and the worker must be available even when no HTTP traffic reaches the app.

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
  STAFETT_EMAIL_FROM='Stafett <login@stafett.dev>' \
  STAFETT_PUBLIC_BASE_URL='https://stafett.dev'
```

- `STAFETT_SIGNING_SECRET` signs outbound callbacks.
- `STAFETT_OPERATOR_PASSWORD` protects `/app` for staff. Customers do not use
  it; they sign in with an emailed link (ADR 0037).
- `STAFETT_SESSION_SECRET` signs dashboard sessions and must be identical on
  every app Machine.
- `STAFETT_RESEND_API_KEY` and `STAFETT_EMAIL_FROM` enable customer login. The
  `From` domain must be verified in the Resend account first, or every send
  fails with a 403 and the login page reports that it could not send.
- `STAFETT_PUBLIC_BASE_URL` is the origin login links point at. It is read from
  configuration rather than the request, so a spoofed `Host` header cannot
  redirect a credential-bearing link elsewhere. Without it, email login stays
  off even with a working API key.

Sign-up is open by default: any address that redeems a link gets an account and
a freshly minted tenant. Set `STAFETT_SIGNUP_ENABLED=false` to keep login
working for existing accounts only.

### Session and rate-limit settings (ADR 0042)

- `STAFETT_PUBLIC_BASE_URL` must be `https://` outside loopback. Config refuses
  a plaintext origin: the login link it builds is a credential.
- The session cookie is `Secure` and named `__Host-stafett_session` whenever that
  origin is https. Override with `STAFETT_SESSION_COOKIE_SECURE` only for a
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
fly scale count 1 --app stafett --process-group app
fly scale count 1 --app stafett --process-group worker
```

The first deploy builds from the repository root with
`deploy/Dockerfile`. A failed release command stops the deployment before the
app or worker is updated.

Check both process groups:

```bash
fly status --app stafett
fly logs --app stafett
curl https://stafett.fly.dev/health
```

`/enqueue` must reject requests without a bearer token on this Postgres-backed
deployment.

## 5. Add `api.stafett.dev`

After the public-deploy blockers are closed:

```bash
fly certs add api.stafett.dev --app stafett
fly certs setup api.stafett.dev --app stafett
```

Add exactly the DNS records Fly reports, then verify:

```bash
fly certs check api.stafett.dev --app stafett
curl https://api.stafett.dev/health
```

Fly Proxy terminates TLS and `force_https` redirects plaintext HTTP.

## Operations

Deploy:

```bash
fly deploy --config deploy/fly.toml --ha=false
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
`STAFETT_SESSION_SECRET`; raise workers only after measuring need. The future
worker process group has no HTTP port, so it cannot use a Fly HTTP health check.
