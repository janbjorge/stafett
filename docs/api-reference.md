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
| `headers` | no | Up to 50 headers to send with the delivery. Each value at most 4,096 bytes. Some names are refused; see below. |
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
the retry is accepted as a new job, with a new `webhook-id`.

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

The worker sends:

```http
POST <url>
content-type: application/json
user-agent: Stafett/0.1.0 (+https://stafett.dev)
webhook-id: 019a4b7c-6c4a-7b32-9f21-2c0a5e4d9b11
webhook-timestamp: 1793350800
webhook-signature: v1,<base64 HMAC-SHA256>
<your headers>

{"order":42}
```

- The body is the `payload`, compact-encoded JSON.
- `webhook-id` is a UUID minted at enqueue. It is the same on every retry and
  replay of the job, and unique across installs. Use it as your idempotency
  key.
- `webhook-timestamp` and `webhook-signature` follow
  [Standard Webhooks](https://www.standardwebhooks.com/) and are new on each
  attempt. Verify them over the raw body.
- Redirects are not followed.

### Headers you can send

Your `headers` are sent with lower-cased names. Stafett sets `content-type:
application/json` itself and replaces any you send. These are refused at
enqueue with `422`, and dropped at delivery if a job got around the api:

- Names starting with `webhook-`, `stafett-`, or `x-stafett-`: Stafett sets
  these itself.
- `host` and `user-agent`.
- Client-address headers: `forwarded`, `x-forwarded-*`, `x-real-ip`,
  `x-client-ip`, `x-originating-ip`, `x-cluster-client-ip`,
  `cf-connecting-ip`, `true-client-ip`, `fastly-client-ip`. Stafett is a queue,
  not a proxy, so there is no client address to forward.

Destinations that need their own auth, such as a third-party API, get it
through `headers`, e.g. `{"authorization": "Bearer …"}`. The header is stored
with the job in your database until the job is delivered or removed.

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
`webhook-id`.
