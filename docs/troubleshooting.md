# Troubleshooting

## Pods fail to start: "missing stafett.pgqueuer"

```text
missing stafett.pgqueuer, stafett.pgqueuer_log; run `stafett-worker setup` against this database first
```

The schema is not installed. In the image the command is `setup`, not
`stafett-worker setup`: `docker run <image> setup`, or the chart's init
container. If the init container itself fails, read its log:

```bash
kubectl -n stafett logs deploy/stafett-worker-api -c setup
```

A permission error there means the role in `DATABASE_URL` can neither create
schema `stafett` nor owns it. See
[Configuration](/docs/configuration).

## Jobs are slow to start, or only start every few seconds

The worker hears about new jobs through Postgres `LISTEN`, and polls every 5
seconds as a fallback. An occasional retry that starts up to 5 seconds after
its backoff ends is expected.

If every new job waits up to 5 seconds, `LISTEN` is not reaching the worker.

A transaction pooler between Stafett and Postgres (PgBouncer in transaction
mode, a managed provider's pooled port) breaks `LISTEN`, and can break
Stafett's queries outright. Use the direct connection string. Pooled
connections are not supported.

## A job is `dead`

List dead jobs with `pgq failed`, then read why one failed with the query in
[Operations](/docs/operations).

| Reason | Means | Do |
|---|---|---|
| `HTTP 4xx` | The destination refused the request. | Fix the URL, auth headers, or payload. Replaying the same job usually fails again. |
| `HTTP 3xx` | The destination redirected. Stafett does not follow redirects. | Enqueue the final URL. |
| `HTTP 5xx`, `HTTP 429` | Still failing on the last attempt. | Replay once the destination recovers, or raise the attempt budget. |
| `timeout` | The connect, a read, or a write took longer than its timeout on the last attempt. | Check the destination's latency. The destination may have processed it. |
| `connect error` | Any other transport failure on the last attempt: DNS, TCP, TLS, or a connection dropped mid-request. | Check name resolution, egress rules, proxy settings, and certificates from the worker pod. If the connection dropped after sending, the destination may have processed it. |
| `unsafe url` | `STAFETT_BLOCK_PRIVATE_URLS` is on and the host is private, or did not resolve. | Turn the setting off for internal destinations, or fix DNS. |
| `unknown envelope version` | A newer Stafett wrote the job, and an older worker read it. | Finish the upgrade, then replay. |

## The receiver rejects the signature

- The receiver must use the exact `STAFETT_SIGNING_SECRET` the worker has,
  including the `whsec_` prefix.
- Verify the raw body bytes. Parsing the JSON and serialising it again
  changes the bytes and breaks the signature.
- Standard Webhooks libraries reject timestamps too far from their own clock
  (5 minutes in most). Check the clocks on both sides.
- The Python `standardwebhooks` library's `verify()` also parses the body as
  JSON, so it raises on a valid signature over a non-JSON body. For those,
  compute the expected signature with `Webhook.sign()` and compare.
- Signatures you set yourself, with the worker's signing off, are sent
  unchanged on every attempt. If they include a timestamp, a late delivery
  (a delay, a backlog, retries, a replay) can arrive outside the receiver's
  window. Sign in the worker instead, or use a credential that does not
  expire.

## The same job arrived twice

Expected occasionally: delivery is at-least-once. A timeout, a worker that
stopped mid-attempt, or a replay can each send a job again. Dedupe on
`webhook-id`, or, with signing off, on an id you put in `headers`.

## Jobs stay `queued` and nothing is delivered

The worker's delivery loop stops when it loses its database connection, for
example when Postgres restarts or fails over. It does not reconnect by itself,
and it logs the error (`connection is closed`) only when the process exits.
Its `/healthz` answers `503` meanwhile.

- **Kubernetes:** the liveness probe restarts the worker, and delivery resumes
  about 30 seconds later.
  Frequent restarts mean something cuts the connection: a pooler, a firewall
  idle timeout, or an unstable database.
- **Docker Compose:** nothing restarts it. Restart the worker by hand
  (`docker compose restart worker`), or give it a healthcheck on
  `/healthz` and a restart policy.

The api keeps accepting jobs meanwhile, so nothing is lost: they are
delivered once a worker is running again.

## `pgq` shows nothing

Set `PGQUEUER_SCHEMA=stafett` and `PGDSN`. Without them `pgq` reads schema
`public`. See [Operations](/docs/operations).

## `POST /enqueue` answers `503`

The api cannot reach Postgres. Right after a database restart or failover,
the first requests can also answer `503` while the api replaces its closed
connections. Nothing was written, with one rare exception
covered in the [API reference](/docs/api-reference): retry with a
`Stafett-Dedupe-Key`.
