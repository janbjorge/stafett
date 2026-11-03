# API reference

The api role serves this HTTP API on port 8000. In Kubernetes the base URL is
the Service, e.g. `http://stafett-worker-api.stafett:8000`. In the quickstart
it is `http://localhost:8000`.

There is no authentication. Anyone who can reach the port can enqueue a POST
to any URL, so keep it off the public internet and limit who can reach it
inside your network.

FastAPI serves the schema at `/openapi.json` and an explorer at `/docs` on the
same port.

## Enqueue

`POST /enqueue`

```json
{
  "url": "https://hooks.example.com/orders",
  "payload": {"order": 42},
  "headers": {"authorization": "Bearer …"},
  "queue": {
    "delay_seconds": 0,
    "dedupe_key": "order-42"
  }
}
```

| Field | Required | Contract |
|---|---|---|
| `url` | yes | `http` or `https`, at most 2,048 characters. |
| `payload` | no | Any JSON value, at most 1 MiB when compactly encoded. Defaults to `null`. |
| `body` | no | Text sent byte for byte (UTF-8) instead of `payload`, at most 1 MiB. Send one or the other. Set its `content-type` in `headers`. |
| `headers` | no | Up to 50 headers to send with the delivery. Each value at most 4,096 characters. See "Headers" below. |
| `queue.delay_seconds` | no | Wait this long before the first attempt. Non-negative integer, default `0`. |
| `queue.dedupe_key` | no | 1 to 256 characters. While a job with this key is queued or in flight, another enqueue with it answers `409`. |

Unknown fields are refused with `422`.

Answers:

| Status | Meaning |
|---|---|
| `202` | Committed. The job is in Postgres and will be delivered. |
| `409` | A job with this `dedupe_key` is queued or in flight. Nothing was written. |
| `422` | The body is invalid. Nothing was written. |
| `503` | The database is unavailable. See below. |

```json
{"id": 1234, "status": "queued", "status_url": "/jobs/1234"}
```

`id` is an integer, unique within one database.

**A `503` is almost always "nothing written".** The exception: if the
connection drops during the commit itself, the job may have been committed.
Retrying with a `dedupe_key` answers `409` if the first attempt landed and
that job is still queued or in flight. If it was already delivered or dead,
the retry is accepted as a new job, with a new `webhook-id` when signing is on.

**Enqueue is not part of your transaction.** If your service commits its own
data and then crashes before calling `POST /enqueue`, the job is never
queued. Call enqueue after your commit and retry it until you get `202` or
`409`.

## Job status

`GET /jobs/{id}`

```json
{"id": 1234, "status": "retrying", "attempts": 2, "created_at": "2026-11-03T09:00:00Z"}
```

| Status | Meaning |
|---|---|
| `queued` | Waiting for its first attempt. |
| `delivering` | A worker is running an attempt now. |
| `retrying` | At least one attempt failed; waiting for the next. |
| `delivered` | The destination answered `2xx`. |
| `dead` | Not retryable, or out of attempts. Kept for replay. |
| `canceled` | Canceled before it was delivered. |

`attempts` counts every attempt over the job's life, replays included, so it
only ever goes up. Unknown id: `404`. Database unavailable: `503`.

## Cancel

`DELETE /jobs/{id}`

Answers `204` for any job that exists. A job that is `queued` or `retrying`
becomes `canceled` and is never sent. A job that is `delivering`, or already
finished, is left alone: check `GET /jobs/{id}` for what happened. Unknown id:
`404`.

## Health

`GET /healthz`

```json
{"status": "ok", "version": "0.1.0"}
```

Served by both roles. On a worker it answers `503` once the delivery loop has
stopped, so a liveness probe restarts it.

## The delivery request

The worker sends a `POST` to `url`. You decide the body and the headers;
Stafett adds only what you left out, and signs the request if the worker has
a signing secret.

With signing on (`STAFETT_SIGNING_SECRET` set):

```http
POST <url>
content-type: application/json
user-agent: Stafett/0.1.0 (+https://stafett.dev)
<your headers>
webhook-id: 019a4b7c-6c4a-7b32-9f21-2c0a5e4d9b11
webhook-timestamp: 1793350800
webhook-signature: v1,<base64 HMAC-SHA256>

{"order":42}
```

With signing off, the same request without the three `webhook-*` lines.

- **Body:** `payload` as compact JSON, or `body` exactly as you sent it.
- **Defaults:** `content-type: application/json` for a `payload`, and
  Stafett's `user-agent`. Each applies only when your `headers` do not set
  that name. A `body` gets no `content-type` unless you set one.
- **Signing** follows [Standard Webhooks](https://www.standardwebhooks.com/),
  over the exact bytes sent:
  - `webhook-id` is a UUID minted at enqueue. It is the same on every retry
    and replay of the job, and unique across installs. Use it as your
    idempotency key.
  - `webhook-timestamp` and `webhook-signature` are new on each attempt, so a
    retry or a replay never carries a stale signature.
  - These three replace any of the same name in your `headers`. Other
    `webhook-*` headers you set are sent as given.
- Redirects are not followed.

### Headers

Your `headers` are sent as given, with lower-cased names. That includes
`authorization`, `user-agent`, `content-type`, `host`, `x-forwarded-*`, and,
with signing off, your own `webhook-*` signature headers.

Only what HTTP cannot carry is refused at enqueue with `422`, and dropped at
delivery if a job got around the api:

- framing headers, which the HTTP client sets from the body it sends:
  `content-length`, `transfer-encoding`, `connection`, `keep-alive`,
  `proxy-connection`, `te`, `upgrade`;
- a name that is not a valid HTTP token;
- a value with anything but visible ASCII, space, and tab (a line break
  would split the request);
- two names that differ only in case.

Headers are stored with the job in your database until it is delivered or
removed, so a token in `authorization` sits in the `stafett` schema
meanwhile.

**Signing it yourself.** With the worker's signing off, you can send your own
signature headers. If your scheme includes a timestamp, remember a job can go
out well after you signed it: a `delay_seconds`, a backlog, a database outage,
retries, or a replay from the dead-letter queue. A receiver that rejects old
timestamps (Standard Webhooks allows 5 minutes) answers `4xx`, and the job is
dead. Static credentials, such as a bearer token or an API key, never
expire this way.

### Retries

| Destination answer | Result |
|---|---|
| `2xx` | `delivered` |
| `429`, `5xx`, timeout, connection error | Retry after backoff, while attempts remain; otherwise `dead`. |
| Any other status, including `3xx` and `4xx` | `dead` at once. |

Each failed attempt records a reason in Postgres:
`HTTP <code>`, `timeout`, `connect error`, `unsafe url`, or
`unknown envelope version`. [Operations](/docs/operations) shows how to read
it.

Delivery is at-least-once. A job whose attempt timed out after the
destination processed it is sent again. Make receivers dedupe on
`webhook-id`, or, with signing off, on an id you put in `headers`.
