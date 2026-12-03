# Operations

Stafett keeps no state of its own beyond pgqueuer's tables in schema
`stafett`. Inspecting, replaying, and cleaning up jobs uses pgqueuer's `pgq`
command, which ships in the Stafett image.

## Running `pgq`

`pgq` reads its connection and schema from the environment. Inside a Stafett
container:

```bash
kubectl -n stafett exec deploy/stafett-worker-deliver -- sh -c \
  'PGDSN=$DATABASE_URL PGQUEUER_SCHEMA=stafett PGQUEUER_CHANNEL=stafett_ch_pgqueuer pgq <command>'
```

With Docker Compose, swap the first line for
`docker compose exec deliver sh -c`. The examples below show only
`pgq <command>`.

Always set `PGQUEUER_SCHEMA=stafett`. Without it `pgq` uses the
connection's `search_path`, usually schema `public`, which is empty or holds a
different pgqueuer install.

## Common tasks

| Task | Command |
|---|---|
| List dead jobs (25 by default; `-n` for more) | `pgq failed` |
| The same, as JSON | `pgq failed --json` |
| Why a job failed | the SQL below |
| Replay dead jobs | `pgq requeue <id> [<id> …]` |
| How many jobs wait, and how old the oldest is | `pgq backlog` |
| Jobs stuck in `delivering` | `pgq stale` |
| Worker processes holding jobs | `pgq workers` |
| Live terminal dashboard | `pgq dashboard` |

Run `pgq <command> --help` for the options.

`pgq failed` shows pgqueuer's own attempt counter, which counts retries in the
current cycle and resets on replay.

Each failed attempt records its reason, such as `HTTP 404` or `connect
error`, in pgqueuer's log. `pgq failed` does not show it; query it:

```sql
SELECT created, status, traceback->>'exception_message' AS reason
FROM stafett.pgqueuer_log
WHERE job_id = 1234 AND traceback IS NOT NULL
ORDER BY id;
```

`pgq web`, pgqueuer's browser dashboard, is not in the image: it needs
pgqueuer's `web` extra. If you install it elsewhere, set both
`PGQUEUER_WEB_USER` and `PGQUEUER_WEB_PASSWORD`, because it shows every job's
URL, headers, and payload, and keep it internal.

## Replay

```text
  [ dead ] ── pgq requeue <id> ──► [ retrying ] ──► deliver picks it up
                                                      within 5 seconds
```

A replay gives the job a fresh retry budget. The receiver sees the same
`webhook-id` as before, and the attempt count keeps climbing across replays.

A replay can fail with a unique-key error if the job had a
`Stafett-Dedupe-Key` and a newer job with the same key is queued or in
flight.

Fix the cause first: replaying into a destination that still answers `404`
kills the job again on its first attempt.

## What to watch

| Signal | Where | Worry when |
|---|---|---|
| Backlog size and age | `pgq backlog` | It grows for longer than your destinations' slowest normal period. |
| Dead jobs | `pgq failed` | Any new ones: each is a delivery that did not happen. |
| Stale jobs | `pgq stale` | Any. A live `deliver` pod re-picks a job 30 s after its pod stopped sending heartbeats, and the destination may see a repeat. Jobs stale for 5 minutes (the default threshold) mean no `deliver` pod is picking them up. |
| Delivery liveness | `deliver` pod restarts (it exits when it loses Postgres) | Restarts repeat: check the `deliver` log and the database connection. |
| Table health | `pg_stat_user_tables` for `stafett.pgqueuer` | `n_dead_tup` stays high: autovacuum is not keeping up. |

Stafett logs to stderr. It never logs payloads, destination URLs, headers, or
the signing secret. A `deliver` pod whose delivery loop stopped logs the
error only when the process exits.

## Postgres housekeeping

The queue table churns: every delivered job is a deleted row. pgqueuer applies
autovacuum settings tuned for its tables:

```bash
pgq autovac              # apply them to schema stafett
pgq autovac --rollback   # back to Postgres defaults
```

Two tables grow without bound, and Stafett never deletes from them:

- `stafett.pgqueuer_log` keeps a row for every enqueue, attempt, and cancel.
  It is the only record of finished jobs.
- `stafett.pgqueuer_statistics` holds per-second counts that pgqueuer rolls
  up from the log.

To bound them, delete old rows yourself, for example older than 30 days, from
a scheduled job such as a Kubernetes CronJob or `pg_cron`:

```sql
DELETE FROM stafett.pgqueuer_log WHERE created < now() - INTERVAL '30 days';
DELETE FROM stafett.pgqueuer_statistics WHERE created < now() - INTERVAL '30 days';
```

After that, jobs that finished before the cut-off leave no record.

## Signing secret rotation

There is one signing secret per install, and no overlap window yet. Rotating
it means:

1. Update `STAFETT_SIGNING_SECRET` in the Secret.
2. Restart `deliver` (`kubectl rollout restart deploy/stafett-worker-deliver`).
3. Update every receiver.

Deliveries between steps 2 and 3 fail verification at the receiver. If the
receiver answers `4xx`, those jobs are dead; replay them once the receivers
have the new secret.

## Upgrades

New pods run `setup` before they start, which upgrades the schema in place.
Jobs written by a newer version that an older `deliver` does not understand
are dead with reason `unknown envelope version`; replay them once every
`deliver` pod is upgraded.

## Troubleshooting

### Pods fail to start: "missing stafett.pgqueuer"

```text
missing stafett.pgqueuer, stafett.pgqueuer_log; run the image with `setup` against this database first
```

The schema is not installed. Run `docker run <image> setup` with either
image, or let the chart's init container do it. If the init container itself fails, read its log:

```bash
kubectl -n stafett logs deploy/stafett-worker-enqueue -c setup
```

A permission error there means the role in `DATABASE_URL` can neither create
schema `stafett` nor owns it. See
[Configuration](reference.md#the-database-connection).

### Jobs are slow to start, or only start every few seconds

`deliver` hears about new jobs through Postgres `LISTEN`, and polls every 5
seconds as a fallback. A retry that starts up to 5 seconds after its backoff
ends is expected; waits under 5 seconds often stretch to about 5.

If every new job waits up to 5 seconds, `LISTEN` is not reaching `deliver`.

A transaction pooler between Stafett and Postgres (PgBouncer in transaction
mode, a managed provider's pooled port) breaks `LISTEN`, and can break
Stafett's queries outright. Use the direct connection string. Pooled
connections are not supported.

### A job is `dead`

List dead jobs with `pgq failed`, then read why one failed with the query in
[Common tasks](#common-tasks).

| Reason | Means | Do |
|---|---|---|
| `HTTP 4xx` | The destination refused the request. | Fix the URL, auth headers, or payload. Replaying the same job usually fails again. |
| `HTTP 3xx` | The destination redirected. Stafett does not follow redirects. | Enqueue the final URL. |
| `HTTP 5xx`, `HTTP 429` | Still failing on the last attempt. | Replay once the destination recovers, or raise the attempt budget. |
| `timeout` | The connect, a read, or a write took longer than its timeout on the last attempt. | Check the destination's latency. The destination may have processed it. |
| `connect error` | Any other transport failure on the last attempt: DNS, TCP, TLS, or a connection dropped mid-request. | Check name resolution, egress rules, proxy settings, and certificates from the worker pod. If the connection dropped after sending, the destination may have processed it. |
| `unknown envelope version` | A newer Stafett wrote the job, and an older `deliver` read it. | Finish the upgrade, then replay. |

### The receiver rejects the signature

- The receiver must use the exact `STAFETT_SIGNING_SECRET` `deliver` has,
  including the `whsec_` prefix.
- Verify the raw body bytes. Parsing the JSON and serialising it again
  changes the bytes and breaks the signature.
- Standard Webhooks libraries reject timestamps too far from their own clock
  (5 minutes in most). Check the clocks on both sides.
- The Python `standardwebhooks` library's `verify()` also parses the body as
  JSON by default, so it raises on a valid signature over a non-JSON body.
  Pass `json_parse=False` for those.
- Signatures you set yourself, with `deliver`'s signing off, are sent
  unchanged on every attempt. If they include a timestamp, a late delivery
  (a delay, a backlog, retries, a replay) can arrive outside the receiver's
  window. Let `deliver` sign instead, or use a credential that does not
  expire.

### The same job arrived twice

Expected occasionally: delivery is at-least-once. A timeout, a `deliver` pod
that stopped mid-attempt, or a replay can each send a job again. Dedupe on
`webhook-id`, or, with signing off, on an id header of your own.

### Jobs stay `queued` and nothing is delivered

`deliver` exits when it loses its database connection, for example when
Postgres restarts or fails over. It does not reconnect by itself. The
orchestrator restarts it, and delivery resumes.

- **Kubernetes:** the kubelet restarts `deliver`.
  Frequent restarts mean something cuts the connection: a pooler, a firewall
  idle timeout, or an unstable database.
- **Docker Compose:** the quickstart sets `restart: unless-stopped`. In your
  own Compose file, set a restart policy on `deliver`.

`enqueue` keeps accepting jobs meanwhile, so nothing is lost: they are
delivered once `deliver` is running again.

### `pgq` shows nothing

Set `PGQUEUER_SCHEMA=stafett` and `PGDSN`. See [Running `pgq`](#running-pgq).

### `POST /enqueue` answers `503`

`enqueue` cannot reach Postgres. Right after a database restart or failover,
the first requests can also answer `503` while `enqueue` replaces its closed
connections. Nothing was written, with one rare exception
covered in the [API reference](reference.md#enqueue): retry with a
`Stafett-Dedupe-Key`.
