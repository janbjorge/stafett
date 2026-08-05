# Getting started

Give Stafett a job and an HTTPS destination. Stafett stores the job, POSTs the
payload to that URL, and handles retries and dead-lettering. The destination can
be your own endpoint or a third-party API.

## Enqueue a job

Use the `stf_` bearer token issued for your account:

```bash
curl -X POST https://api.stafett.dev/enqueue \
  -H 'Authorization: Bearer stf_…' \
  -H 'Content-Type: application/json' \
  -d '{
    "url": "https://api.example.com/hooks/ship",
    "payload": {"order": 42}
  }'
```

Stafett returns `202 Accepted` immediately:

```json
{
  "id": "018f3b7c-6c4a-7b32-9f21-2c0a5e4d9b11",
  "status": "queued",
  "status_url": "/jobs/018f3b7c-6c4a-7b32-9f21-2c0a5e4d9b11"
}
```

The request schedules delivery; it does not wait for the destination to finish.

## Check the result

Poll the returned status URL with the same bearer token:

```bash
curl https://api.stafett.dev/jobs/018f3b7c-6c4a-7b32-9f21-2c0a5e4d9b11 \
  -H 'Authorization: Bearer stf_…'
```

The status moves through `queued`, `delivering`, `retrying`, `delivered`, or
`dead`.

Tip: follow one job live instead of polling. Same URL, add
`Accept: text/event-stream` and use curl's `-N` so output is not buffered:

```bash
curl -N https://api.stafett.dev/jobs/018f3b7c-6c4a-7b32-9f21-2c0a5e4d9b11 \
  -H 'Authorization: Bearer stf_…' \
  -H 'Accept: text/event-stream'
```

You get a `status` event immediately, another on each change, then `end` when
the job is finished and the connection closes. Details in the
[API reference](/docs/api-reference#following-a-job-live-sse).

## Receive the delivery

Stafett POSTs the JSON payload to the `url` you supplied. Every delivery
includes the Standard Webhooks `webhook-id`, `webhook-timestamp`, and
`webhook-signature` headers. When you own the endpoint, verify the signature
with a Standard Webhooks-compatible library before processing the body. When the
destination is a third-party API, pass its auth in `headers` instead — it will
ignore Stafett's signing headers.

Delivery is at-least-once. The same job may arrive more than once, so make the
destination tolerate repeats. The stable `webhook-id` is the Stafett job ID and
is the recommended idempotency key for endpoints you control.

See the [API reference](/docs/api-reference) for fields, limits, and retry
behavior, or try the [interactive OpenAPI explorer](/api-docs).
