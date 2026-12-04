# Reference

## Configuration

Stafett reads its configuration from environment variables only. There is no
config file. Unknown variables are ignored, so check a name against this page
rather than assuming a value took effect.

The role is not configuration: it is the command. `enqueue` serves the HTTP
API and `deliver` sends the deliveries. Every install runs at least one of
each. The `setup` command installs the schema.

### Required

| Variable | Roles | Meaning |
|---|---|---|
| `DATABASE_URL` | both, and `setup` | Postgres connection string, e.g. `postgresql://user:password@host:5432/db`. Must be a **direct** connection; see below. |

### Signing

| Variable | Roles | Meaning |
|---|---|---|
| `STAFETT_SIGNING_SECRET` | `deliver` | Optional. Standard Webhooks secret, `whsec_` plus base64. Set, every attempt is signed and receivers verify with the same value. Unset, deliveries carry no signature headers. `enqueue` never needs it. |

Generate a signing secret:

```bash
echo "whsec_$(openssl rand -base64 24)"
```

`deliver` logs `signing off` at startup when the secret is unset. Signing is
per install: every delivery is signed, or none is. With it off you can send
your own signature headers; see the
[API reference](#headers) for the timestamp caveat.

### Delivery

All optional. They apply to `deliver`.

| Variable | Default | Meaning |
|---|---|---|
| `STAFETT_MAX_DELIVERY_ATTEMPTS` | `5` | Attempts before a job is dead. At least 1. |
| `STAFETT_DELIVERY_TIMEOUT_SECONDS` | `30.0` | Longest wait for each read or write during an attempt. A destination that keeps trickling data can hold an attempt longer. |
| `STAFETT_CONCURRENCY` | `10` | Deliveries in flight per `deliver` process. At least 2. |

The wait before attempt *n + 1* is
`1 s × 2^(n − 1)`, capped at the maximum. With the defaults that
is 1 s, 2 s, 4 s, then 8 s. A retry never runs early, but it can run up to
5 seconds late, when `deliver` finds it on its 5-second poll instead of
waking for it. Waits under 5 seconds often stretch to about 5 seconds.

`STAFETT_CONCURRENCY` is per process. Total concurrency is `deliver` replicas ×
`STAFETT_CONCURRENCY`, and one destination can receive that many requests at
once.

The worker POSTs to any URL a caller gives it, internal addresses included.
Limit where deliveries may go with an egress NetworkPolicy or the host
firewall, and keep the `enqueue` port private.

### Network

Outbound deliveries honour the standard `HTTPS_PROXY`, `HTTP_PROXY`,
`ALL_PROXY`, and `NO_PROXY` variables. For destinations behind a private
certificate authority, mount its certificate and point `SSL_CERT_FILE` (or
`SSL_CERT_DIR`) at it. Stafett makes no outbound calls besides deliveries.

### Logs

Both roles log plain text to stderr, one line per event. Stafett never logs
payloads, destination URLs, headers, or the signing secret.

### The database connection

`DATABASE_URL` is the only database setting. `deliver` uses Postgres
`LISTEN` on it to hear about new jobs, and `LISTEN` only works on a session
that stays yours. Transaction poolers (PgBouncer in transaction mode, Supabase's
pooler on port 6543, and similar) hand the session to other clients and break
it. Point Stafett at the database directly.

The role in `DATABASE_URL` needs one of:

- `CREATE` on the database, so `setup` can create schema `stafett`, or
- ownership of a schema `stafett` that a DBA created first:

  ```sql
  CREATE SCHEMA stafett AUTHORIZATION stafett_app;
  ```

No superuser is needed. The Helm chart and the Kubernetes example run
`setup` in every pod with this same connection, so the role needs those rights
at runtime too.

### pgqueuer variables

Stafett sets its schema (`stafett`) and NOTIFY channel (`stafett_ch_pgqueuer`)
in code, so `PGQUEUER_SCHEMA` and `PGQUEUER_CHANNEL` do not move it, and a
pgqueuer you already run elsewhere in the same database is unaffected.

Other pgqueuer settings are still read from the environment, and Stafett does
not work with them changed. Keep `PGQUEUER_PREFIX`, `PGQUEUER_DURABILITY`,
pgqueuer's table-name variables, and `QUEUE_TABLE` out of Stafett's
containers.

The `pgq` operator tool is different: it does read them. See
[Operations](operations.md).

## HTTP API

The image run with the `enqueue` command serves this HTTP API on port 8000. In Kubernetes
the base URL is the Service, e.g.
`http://stafett-worker-enqueue.stafett:8000`. In the quickstart it is
`http://localhost:8000`.

There is no authentication. Anyone who can reach the port can enqueue a POST
to any URL, so keep it off the public internet and limit who can reach it
inside your network.

FastAPI serves the schema at `/openapi.json` and an explorer at `/docs` on the
same port.

### Enqueue

`POST /enqueue`

The request body is the payload, sent to the destination byte for byte.
Everything else is a request header.

```sh
curl -X POST http://localhost:8000/enqueue \
  -H 'content-type: application/json' \
  -H 'stafett-url: https://hooks.example.com/orders' \
  -H 'stafett-dedupe-key: order-42' \
  -H 'stafett-header-authorization: Bearer …' \
  --data-binary '{"order": 42}'
```

| Part | Required | Contract |
|---|---|---|
| Body | no | Any UTF-8 text, at most 1 MiB. Stafett never parses or re-encodes it. Empty by default. |
| `Content-Type` | no | Sent as the delivery's `content-type`. Without it, none is sent. |
| `Stafett-Url` | yes | `http` or `https`, at most 2,048 characters. |
| `Stafett-Header-<name>` | no | Sent as `<name>`. Up to 50, counting `Content-Type`. Each value at most 4,096 characters. See "Headers" below. |
| `Stafett-Dedupe-Key` | no | 1 to 256 characters. While a job with this key is queued or in flight, another enqueue with it answers `409`. |

Other request headers, such as your client's `user-agent`, are not sent on.
An unknown or repeated `Stafett-*` header is refused with `422`, so a typo
cannot silently drop an option.

Answers:

| Status | Meaning |
|---|---|
| `202` | Committed. The job is in Postgres and will be delivered. |
| `409` | A job with this `Stafett-Dedupe-Key` is queued or in flight. Nothing was written. |
| `422` | The request breaks a limit above. Nothing was written. |
| `503` | The database is unavailable. See below. |

```json
{"id": 1234, "status": "queued"}
```

`id` is an integer, unique within one database.

**A `503` is almost always "nothing written".** The exception: if the
connection drops during the commit itself, the job may have been committed.
Retrying with a `Stafett-Dedupe-Key` answers `409` if the first attempt
landed and that job is still queued or in flight. If it was already delivered
or dead, the retry is accepted as a new job, with a new `webhook-id` when
signing is on.

**Enqueue is not part of your transaction.** If your service commits its own
data and then crashes before calling `POST /enqueue`, the job is never
queued. Call enqueue after your commit and retry it until you get `202` or
`409`. A Python app on pgqueuer can enqueue inside its transaction instead:
see [Enqueue in your own transaction](#enqueue-in-your-own-transaction).

### Health

`GET /healthz`

```json
{"status": "ok", "version": "0.2.0"}
```

It runs a query on the database. If the database cannot be reached within 2 seconds, it answers `503`.

Served by `enqueue` only. `deliver` has no HTTP endpoint.

### The delivery request

`deliver` sends a `POST` to `Stafett-Url`. You decide the body and the
headers; Stafett adds only what you left out, and signs the request if
`deliver` has a signing secret.

With signing on (`STAFETT_SIGNING_SECRET` set):

```http
POST <url>
content-type: application/json
user-agent: Stafett/0.2.0 (+https://stafett.dev)
<your headers>
webhook-id: 019a4b7c-6c4a-7b32-9f21-2c0a5e4d9b11
webhook-timestamp: 1793350800
webhook-signature: v1,<base64 HMAC-SHA256>

{"order":42}
```

With signing off, the same request without the three `webhook-*` lines.

- **Body:** exactly the bytes you sent.
- **Defaults:** Stafett's `user-agent`, only when you did not set one. There
  is no `content-type` guess.
- **Signing** follows [Standard Webhooks](https://www.standardwebhooks.com/),
  over the exact bytes sent:
  - `webhook-id` is a UUID minted at enqueue. It is the same on every retry
    and replay of the job, and unique across installs. Use it as your
    idempotency key.
  - `webhook-timestamp` and `webhook-signature` are new on each attempt, so a
    retry or a replay never carries a stale signature.
  - These three replace any of the same name you set. Other
    `webhook-*` headers you set are sent as given.
- Redirects are not followed.

#### Headers

Each `Stafett-Header-<name>` is sent as `<name>`, lower-cased, with its
value as given. That includes
`authorization`, `user-agent`, `content-type`, `host`, `x-forwarded-*`, and,
with signing off, your own `webhook-*` signature headers.

Only what HTTP cannot carry is refused at enqueue with `422`, and dropped at
delivery if a job got around `enqueue`:

- framing headers, which the HTTP client sets from the body it sends:
  `content-length`, `transfer-encoding`, `connection`, `keep-alive`,
  `proxy-connection`, `te`, `upgrade`;
- a name that is not a valid HTTP token;
- a value with anything but visible ASCII, space, and tab (a line break
  would split the request);
- the same name twice.

Headers are stored with the job in your database until it is delivered or
removed, so a token in `authorization` sits in the `stafett` schema
meanwhile.

**Signing it yourself.** With `deliver`'s signing off, you can send your own
signature headers. If your scheme includes a timestamp, remember a job can go
out well after you signed it: a backlog, a
database outage, retries, or a replay from the dead-letter queue. A receiver
that rejects old timestamps (Standard Webhooks allows 5 minutes) answers `4xx`, and the job is
dead. Static credentials, such as a bearer token or an API key, never
expire this way.

#### Retries

| Destination answer | Result |
|---|---|
| `2xx` | `delivered` |
| `429`, `5xx`, timeout, connection error | Retry after backoff, while attempts remain; otherwise `dead`. |
| Any other status, including `3xx` and `4xx` | `dead` at once. |

Each failed attempt records a reason in Postgres:
`HTTP <code>`, `timeout`, `connect error`,
`unknown envelope version`, or `missing envelope` (a queue row with no
request, written around `enqueue`). [Operations](operations.md) shows how to read
it.

Delivery is at-least-once. A job whose attempt timed out after the
destination processed it is sent again. Make receivers dedupe on
`webhook-id`, or, with signing off, on an id header of your own.

## Enqueue in your own transaction

Use this only if your app is Python on pgqueuer and shares Stafett's Postgres.
The delivery then commits or rolls back with your own writes. Everyone else
uses `POST /enqueue`.

```python
import json
import uuid

import asyncpg
from pgqueuer import Queries
from pgqueuer.domain.settings import DBSettings, Durability
from pgqueuer.domain.types import Channel

# Pinned, so PGQUEUER_* variables cannot redirect the job.
STAFETT = DBSettings(
    prefix="",
    db_schema="stafett",
    channel=Channel("stafett_ch_pgqueuer"),
    function="fn_pgqueuer_changed",
    statistics_table="pgqueuer_statistics",
    queue_status_type="pgqueuer_status",
    queue_table="pgqueuer",
    queue_table_log="pgqueuer_log",
    trigger="tg_pgqueuer_changed",
    schedules_table="pgqueuer_schedules",
    durability=Durability.durable,
)


async def enqueue_delivery(
    connection: asyncpg.Connection,
    *,
    url: str,
    body: str,
    headers: dict[str, str] | None = None,
    dedupe_key: str | None = None,
) -> int:
    envelope = {
        "v": 3,
        "msg_id": str(uuid.uuid7()),
        "url": url,
        "payload": body,
        "headers": headers or {},
    }
    [job_id] = await Queries.from_asyncpg_connection(connection, STAFETT).enqueue(
        "stafett.deliver",
        json.dumps(envelope).encode(),
        dedupe_key=dedupe_key,
        on_conflict="raise",
    )
    return int(job_id)
```

Call it inside `async with connection.transaction():`, next to your own
writes. The job joins whatever transaction the connection is in, so a
rollback removes it.

- `body` is UTF-8 text, sent byte for byte. Put its `content-type` in
  `headers`; `POST /enqueue` would store it there.
- `uuid.uuid7()` needs Python 3.14. Older Python can use `uuid.uuid4()`.
- A `dedupe_key` that is already queued or in flight raises pgqueuer's
  `DuplicateJobError`.
- The database role needs the same rights as the role Stafett runs with. See
  [The database connection](#the-database-connection).
- Keep a `jsonb` type codec off this connection. pgqueuer passes its headers
  column as text, and a codec encodes it a second time. The job still
  delivers, but `pgq failed` cannot read that column.

The envelope format and these settings are part of the contract: a change to
either comes with a new envelope version that still reads this one.

## How delivery works

### One job, start to finish

```text
your service      enqueue         Postgres           deliver       destination
    │                │               │                  │               │
    │ POST /enqueue  │               │                  │               │
    │───────────────►│ validate      │                  │               │
    │                │ INSERT job    │                  │               │
    │                │──────────────►│                  │               │
    │                │ COMMIT        │ NOTIFY           │               │
    │                │──────────────►│─────────────────►│               │
    │  202 {id}      │               │                  │               │
    │◄───────────────│               │ dequeue, lock    │               │
    │                │               │◄─────────────────│               │
    │                │               │                  │ POST          │
    │                │               │                  │──────────────►│
    │                │               │                  │     2xx       │
    │                │               │ delete row,      │◄──────────────│
    │                │               │ log "successful" │               │
    │                │               │◄─────────────────│               │
```

1. `enqueue` validates the request, writes the job, and commits. Only then does
   it answer `202` with the job id.
2. Postgres `NOTIFY` wakes a `deliver` pod within milliseconds. One that misses
   the notification finds the job on its next poll, at most 5 seconds later.
3. `deliver` locks the job, so no other replica takes it, and POSTs the
   payload. With a signing secret, it adds Standard Webhooks signature
   headers.
4. A `2xx` removes the job from the queue and logs it as delivered. Anything
   else either schedules a retry or moves the job to the dead-letter queue.

### Retries and the dead-letter queue

```text
         POST /enqueue
              │
              ▼
       ┌──────────────┐
       │    queued    │
       └──────┬───────┘
              │ deliver picks it up
              ▼
       ┌──────────────┐  5xx, 429, timeout,   ┌────────────┐
       │  delivering  │── connect error ─────►│  retrying  │
       │              │◄──────────────────────│            │
       └──┬────────┬──┘   backoff elapsed     └────────────┘
          │        │
      2xx │        │ 3xx or 4xx, or a retryable
          │        │ failure on the last attempt
          ▼        ▼
    ┌───────────┐ ┌──────┐
    │ delivered │ │ dead │
    └───────────┘ └──┬───┘
                     │
                     └── pgq requeue <id> (replay) ──► retrying
```

- Default budget: 5 attempts. Waits between them are 1 s, 2 s, 4 s, 8 s,
  doubling up to a 5-minute cap. A retry never starts early, but it can start
  up to 5 seconds late, when `deliver` picks it up on its 5-second poll
  instead of on time. Waits under 5 seconds, such as the first three
  defaults, often stretch to about 5 seconds. All of it is configurable
  ([Configuration](#configuration)).
- A `dead` job stays in Postgres with its full request, so you can replay it
  once the destination is fixed. A replay gives it a fresh retry budget. The
  attempt history keeps climbing across replays.

### Delivery guarantee

Delivery is **at-least-once**, and typically once. If an attempt times out or
the connection drops after the request went out, Stafett cannot know whether
the destination processed it, so it retries. Receivers must tolerate repeats:
dedupe on the `webhook-id` header, which stays the same across every retry
and replay of one job. With signing off, Stafett adds no id, so send one of
your own as a `Stafett-Header-<name>` header.

Stafett does not guarantee ordering. Jobs run concurrently across replicas,
and a retrying job falls behind newer ones.

### What Stafett stores

Everything lives in schema `stafett` in your database, created by pgqueuer's
own upgrade (`setup`):

| Table | Holds |
|---|---|
| `stafett.pgqueuer` | One row per job that is queued, in flight, or dead. Deleted when the job is delivered. |
| `stafett.pgqueuer_log` | History: enqueue, every attempt with its reason, cancel, replay. Grows until you prune it ([Operations](operations.md)). |
| `stafett.pgqueuer_statistics` | Per-second counts rolled up from the log. Also grows until pruned. |
| `stafett.pgqueuer_schedules` | pgqueuer's cron schedules. Stafett does not use it. |

`setup` also creates pgqueuer's status type, and the function and trigger that
send `NOTIFY` on new jobs.

The signing secret lives only in `deliver`'s environment, never in the
database. Someone who can read the database still cannot forge a signed
delivery. Headers you enqueue, tokens included, are stored with the job.

Stafett's NOTIFY channel is `stafett_ch_pgqueuer`, so it does not collide
with a pgqueuer you already run in the same database.
