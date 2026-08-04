# API reference

Base URL: `https://api.stafett.dev`

All job endpoints require:

```http
Authorization: Bearer stf_…
```

Prefer to click around? The [interactive OpenAPI explorer](/api-docs) has the
full schema, request/response examples, and a built-in "Authorize" button, and
the raw spec is at [`/openapi.json`](/openapi.json).

## Enqueue

`POST /enqueue`

```json
{
  "callback_url": "https://api.example.com/hooks/ship",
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
| `callback_url` | yes | HTTPS URL, at most 2,048 characters |
| `payload` | no | Any JSON value, at most 1 MiB when compactly encoded; defaults to `null` |
| `headers` | no | Up to 50 string headers; each value at most 4,096 characters |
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
- `delivered`: the callback returned a `2xx` response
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

From a browser, `EventSource` sends the right `Accept` header on its own. Close
it on `end`, or it reconnects and is told the same terminal state again:

```js
const source = new EventSource("/jobs/018f3b7c-…");
source.addEventListener("status", (e) => render(JSON.parse(e.data)));
source.addEventListener("end", () => source.close());
```

One connection follows one job. To track many at once, poll `GET /jobs/{id}`.

## Cancel a job

`DELETE /jobs/{id}`

Best-effort cancel. Returns `204` when the job exists for the authenticated
tenant:

- If the job is still `queued`, it becomes `canceled` and is removed from the
  delivery queue — no callback will be sent.
- If delivery has already started (`delivering` / `retrying`) or the job is
  finished, the request succeeds without stopping in-flight work. Poll
  `GET /jobs/{id}` for the real outcome.

An unknown job ID returns `404`.

## Delivery and retries

Stafett POSTs the exact JSON payload bytes to `callback_url`.

- `2xx` marks the job delivered.
- Connection failures, timeouts, `429`, and `5xx` responses retry with
  exponential backoff while attempts remain.
- Other non-`2xx` responses move the job directly to `dead`.
- A retryable failure on the final configured attempt also moves to `dead`.

Delivery is at-least-once. Callback handlers must be idempotent.

## Callback signatures

Every attempt follows the Standard Webhooks signing contract:

```http
webhook-id: 018f3b7c-6c4a-7b32-9f21-2c0a5e4d9b11
webhook-timestamp: 1785772800
webhook-signature: v1,...
content-type: application/json
```

`webhook-id` is the Stafett job ID and stays stable across retries. Use it as
the idempotency key. `webhook-timestamp` and `webhook-signature` are generated
for each attempt. Stafett's signing headers override any conflicting values in
the enqueue request.

Verify the signature over the raw request body with a Standard
Webhooks-compatible library. Do not parse and re-encode the JSON before
verification.

## Schedules (cron → HTTP)

`POST /schedules`

```json
{
  "name": "nightly-cleanup",
  "cron_expression": "0 3 * * *",
  "callback_url": "https://api.example.com/hooks/cleanup",
  "payload": {"task": "cleanup"},
  "queue": { "priority": 0 }
}
```

| Field | Required | Contract |
|---|---:|---|
| `name` | yes | 1–128 characters |
| `cron_expression` | yes | Five-field cron (minute hour day month weekday) |
| `callback_url` | yes | HTTPS URL, at most 2,048 characters |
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
- `422`: request validation failed
