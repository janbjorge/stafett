# Getting started

Run Stafett on your laptop with Docker Compose, send one job, and watch a
receiver verify its signature. It takes about five minutes. For a cluster,
continue with [Deployment](deployment.md) afterwards.

You need Docker with Compose. Nothing is built: Compose pulls the image. The
Compose file is one self-contained file, also at
`examples/quickstart/compose.yaml` in the repository.

## 1. Start the stack

```bash
curl -fsSLO https://stafett.dev/quickstart/compose.yaml
docker compose up --wait
```

This starts five containers:

```text
  db        Postgres 17
  setup     installs schema "stafett", then exits
  enqueue   runs `enqueue`: the HTTP API, on 127.0.0.1:8000
  deliver   runs `deliver`: signs and sends each job
  receiver  a tiny webhook endpoint that verifies signatures
```

`enqueue` and `deliver` wait for `setup` to finish. `enqueue` listens on
loopback only, because it has no authentication.

## 2. Enqueue a job

```bash
curl -X POST localhost:8000/enqueue \
  -H 'content-type: application/json' \
  -H 'stafett-url: http://receiver:9000/' \
  --data-binary '{"hello": "world"}'
```

Stafett answers `202 Accepted` once the job is committed to Postgres:

```json
{"id": 1, "status": "queued"}
```

`202` means the job is stored, not that it was delivered.

## 3. Check the result

The receiver logs each delivery it verified:

```bash
docker compose logs receiver
```

```text
receiver-1  | verified 019a4b7c-6c4a-7b32-9f21-2c0a5e4d9b11: {'hello': 'world'}
```

To inspect jobs in the queue, open the dashboard at <http://localhost:8000/dashboard/> (step 5 and [Operations](operations.md)).

## 4. Verify signatures in your own receiver

The quickstart's `deliver` has a signing secret, so every delivery carries
Standard Webhooks headers: `webhook-id`, `webhook-timestamp`, and
`webhook-signature`. (Leave `STAFETT_SIGNING_SECRET` unset and `deliver`
signs nothing: the request carries only the headers you set, plus a default
`user-agent`.) Verify them over the raw body with any [Standard Webhooks](https://www.standardwebhooks.com/) library,
using the same secret `deliver` has in `STAFETT_SIGNING_SECRET`:

```python
from standardwebhooks import Webhook

webhook = Webhook("whsec_…")
payload = webhook.verify(raw_body, headers)  # raises if the signature is bad
```

Verify the bytes you received. Parsing the JSON and re-encoding it first
breaks the signature. The quickstart's receiver is
the `receiver` config in the Compose file.

Delivery is at-least-once: a job can occasionally arrive more than once, for
example after a timeout. Dedupe on `webhook-id`; it is the same for every
retry of one job.

## 5. See a failure and a replay

Send a job to a destination that does not answer:

```bash
curl -X POST localhost:8000/enqueue \
  -H 'content-type: application/json' \
  -H 'stafett-url: http://nothing-here:9000/' \
  --data-binary '{}'
```

After five attempts (about 20 seconds) the job is dead. The quickstart sets
`STAFETT_MAX_DELIVERY_ATTEMPTS` to 5 for this demo; the default is 20
attempts, about an hour. Open
<http://localhost:8000/dashboard/failures>, select the job, and choose
"Requeue selected". The job goes back to the queue. The dashboard has no auth
and shows every job's URL, headers, and payload, so keep port 8000 internal.

More in [Operations](operations.md).

## Next

- [How delivery works](reference.md#how-delivery-works): a job's life, retries, and what is stored.
- [Deployment](deployment.md): Postgres requirements and the Helm chart.
- [Reference](reference.md#http-api): every field, status, and header.
