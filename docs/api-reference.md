# API reference

Base URL: `https://api.stafett.dev`

All job endpoints require:

```http
Authorization: Bearer stf_…
```

The [OpenAPI explorer](/api-docs) has the full schema and a built-in Authorize
button. Raw spec: [`/openapi.json`](/openapi.json).

## Enqueue

`POST /enqueue`

```json
{
  "url": "https://api.example.com/hooks/ship",
  "payload": {"order": 42},
  "headers": {"x-source": "checkout"},
  "queue": {
    "delay_seconds": 0,
    "priority": 0,
    "dedupe_key": null
  }
}
```

| Field | Required | Contract |
|---|---:|---|
| `url` | yes | HTTPS URL, at most 2,048 characters. No userinfo. Localhost, metadata, and private/link-local destinations are rejected (`422` at enqueue; a DNS rebind between accept and deliver marks the job `dead` without retry) |
| `payload` | no | Any JSON value, at most 1 MiB when compactly encoded; defaults to `null` |
| `headers` | no | Up to 50 string headers; each value at most 4,096 characters. Names must not start with `stafett-` or `webhook-` (reserved), and origin-describing names are refused: `x-forwarded-*`, `forwarded`, `x-real-ip`, `x-client-ip`, `x-originating-ip`, `x-cluster-client-ip`, `cf-connecting-ip`, `true-client-ip`, `fastly-client-ip`, `host`, `user-agent` |
| `queue` | no | Queue policy object; omit or pass `{}` for defaults |
| `queue.delay_seconds` | no | Non-negative integer; defaults to `0` |
| `queue.priority` | no | Integer from `-100` to `100`; higher values are claimed first; defaults to `0` |
| `queue.dedupe_key` | no | 1–256 character uniqueness key; while a job with this key is queued or in flight, a second enqueue returns `409` |

Returns `202 Accepted`:

```json
{
  "id": "018f3b7c-6c4a-7b32-9f21-2c0a5e4d9b11",
  "status": "queued",
  "status_url": "/jobs/018f3b7c-6c4a-7b32-9f21-2c0a5e4d9b11"
}
```

## Job status

`GET /jobs/{id}`

Returns:

```json
{
  "id": "018f3b7c-6c4a-7b32-9f21-2c0a5e4d9b11",
  "status": "delivered",
  "attempts": 1,
  "created_at": "2026-08-03T16:00:00Z"
}
```

Possible statuses:

- `queued`: waiting for delivery
- `delivering`: an attempt is in progress
- `retrying`: a retryable attempt failed and is backing off
- `delivered`: the destination returned a `2xx` response
- `dead`: the failure is terminal or the retry budget is exhausted
- `canceled`: cancelled before the first delivery attempt

An unknown job ID returns `404`.

## Following a job live (SSE)

Same URL, same auth. Add `Accept: text/event-stream` and the response is a
Server-Sent Events stream instead of a single JSON body:

```bash
curl -N https://api.stafett.dev/jobs/018f3b7c-6c4a-7b32-9f21-2c0a5e4d9b11 \
  -H "Authorization: Bearer stf_…" \
  -H "Accept: text/event-stream"
```

```
event: status
data: {"id":"018f3b7c-…","status":"queued","attempts":0,"created_at":"2026-08-03T16:00:00Z"}

event: status
data: {"id":"018f3b7c-…","status":"retrying","attempts":1,"created_at":"2026-08-03T16:00:00Z"}

event: status
data: {"id":"018f3b7c-…","status":"delivered","attempts":2,"created_at":"2026-08-03T16:00:00Z"}

event: end
data: delivered
```

- The first `status` event carries the same body a plain request returns, so one
  request answers both "what is it now" and "tell me when it changes" — no
  separate poll first.
- A `status` event follows every change. Nothing is sent while the job sits
  still.
- `end` arrives once the job is `delivered`, `dead`, or `canceled`, and the
  server closes the stream. A job that is already finished when you connect gets
  one `status` and one `end`.
- Requests without that `Accept` header are unaffected: `*/*` still returns JSON.
- An unknown job ID is still a plain `404`, not a stream.
- Browser `EventSource` cannot send `Authorization`; use a stream client that
  can, and close on `end`.

One connection follows one job. To track many at once, poll `GET /jobs/{id}`.

## Cancel a job

`DELETE /jobs/{id}`

Best-effort cancel. Returns `204` when the job exists for the authenticated
tenant:

- If the job is still `queued`, it becomes `canceled` and is removed from the
  delivery queue — no delivery will be sent.
- If delivery has already started (`delivering` / `retrying`) or the job is
  finished, the request succeeds without stopping in-flight work. Poll
  `GET /jobs/{id}` for the real outcome.

An unknown job ID returns `404`.

## Delivery and retries

Stafett POSTs the exact JSON payload bytes to `url`.

Defaults: five attempts per cycle; backoff starts at one second, doubles each
retry, capped at five minutes; connect timeout five seconds; overall request
timeout thirty seconds.

- `2xx` marks the job delivered.
- Connection failures, timeouts, `429`, and `5xx` responses retry with
  exponential backoff while attempts remain.
- Other non-`2xx` responses move the job directly to `dead`.
- A retryable failure on the final configured attempt also moves to `dead`.

Delivery is typically exactly once. An attempt that cannot be verified (a
timeout, or a dropped connection after the request went out) is retried
rather than dropped, so the contract is formally at-least-once and
destinations must tolerate repeats. Dedupe on `webhook-id` when repeats
matter.

## Dead-letter and replay

Exhausted or non-retryable jobs become `dead` and stay in the dead-letter queue
with every attempt logged. Replay is control-plane only ([`/app/dlq`](/app/dlq)):
it starts a new cycle with a fresh retry budget. Attempt numbers stay absolute;
history is never rewritten.

## Delivery signatures

Every attempt follows the Standard Webhooks signing contract:

```http
webhook-id: 018f3b7c-6c4a-7b32-9f21-2c0a5e4d9b11
webhook-timestamp: 1785772800
webhook-signature: v1,...
stafett-hops: 0
stafett-tenant: 9f24a0e7c31b5d08
user-agent: Stafett/0.1.0 (+https://stafett.dev/abuse)
content-type: application/json
```

`webhook-id` is the Stafett job ID and stays stable across retries. Use it as
the idempotency key when you own the endpoint. `webhook-timestamp` and
`webhook-signature` are generated for each attempt. Stafett's signing headers
override any conflicting values in the enqueue request.

Verify over the raw request body with a Standard Webhooks-compatible library.
Do not parse and re-encode the JSON before verification. Third-party APIs ignore
these headers; pass their auth in `headers` instead.

## Loop protection

`stafett-hops` is the job's chain depth: 0 for a job enqueued from outside
Stafett, one more for each enqueue made from inside a delivery handler. If
your handler enqueues follow-up work, forward the header on that enqueue.
Chains keep working; an enqueue more than 3 hops from its origin returns
`422 "delivery chain too deep"`, which is what an accidental enqueue loop
looks like. A fresh enqueue without the header always starts at 0, so the
guard only catches handlers that forward it; do not enqueue what you received
verbatim.

The `stafett-*` and `webhook-*` prefixes are reserved: enqueue `headers`
using them are rejected with `422`.

## Attribution

Every delivery carries `user-agent: Stafett/<version> (+https://stafett.dev/abuse)`
and `stafett-tenant`, an opaque 16-character token that is stable for one
account across jobs and retries. Together they let the receiving side identify
the traffic, block a single account rather than all of Stafett, and quote
something we can trace when reporting abuse — pair `stafett-tenant` with the
`webhook-id` of a specific delivery.

The token is a keyed digest, not the account ID, so it discloses nothing about
the sender. Stafett sets both headers itself; they cannot be supplied or
overridden at enqueue.

Because Stafett is a queue rather than a proxy, it never forwards client-IP
headers: there is no live client behind a delivery, and a destination that
trusts `x-forwarded-for` from a proxy would otherwise be reading a value the
enqueuing account chose. Those names are rejected at enqueue and stripped
before delivery.

## Schedules (cron → HTTP)

`POST /schedules`

```json
{
  "name": "nightly-cleanup",
  "cron_expression": "0 3 * * *",
  "url": "https://api.example.com/hooks/cleanup",
  "payload": {"task": "cleanup"},
  "queue": { "priority": 0 }
}
```

| Field | Required | Contract |
|---|---:|---|
| `name` | yes | 1–128 characters |
| `cron_expression` | yes | Five-field cron (minute hour day month weekday) |
| `url` | yes | Same HTTPS and safety rules as enqueue |
| `payload` | no | Same limits as enqueue |
| `headers` | no | Same limits as enqueue |
| `queue` | no | Queue policy object; omit or pass `{}` for defaults |
| `queue.priority` | no | Applied to each enqueued job; `-100`..`100` |

Each fire enqueues a normal delivery job (retries, signing, DLQ unchanged).
Resolution is one minute. Missed slots after downtime are skipped — only the
next upcoming fire is scheduled.

Also available:

- `GET /schedules` — list for the authenticated tenant
- `DELETE /schedules/{id}` — stop future fires

The control plane at `/app/schedules` manages the same resources.

## Common errors

- `401`: bearer token missing, invalid, or revoked
- `404`: job or schedule not found for the authenticated account
- `409`: a job with this `queue.dedupe_key` is already queued or in flight
- `413`: the whole request body is over 2 MiB. The `payload` field itself is
  capped at 1 MiB (`422`); this coarser limit covers everything else in the
  request
- `422`: request validation failed (including an unsafe or non-HTTPS `url`)
- `429`: enqueue admission control. Either the per-minute rate limit was
  exceeded — the response carries a `Retry-After` header in seconds — or the
  account is at its cap of undelivered jobs, which clears as jobs deliver,
  die, or are canceled. Cron schedule fires are never rate limited.
