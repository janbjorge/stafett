# 0005: Header control

**Status:** accepted (2026-10-24), rewritten 2026-11-03 ("Header safety"
became "Header control"; the earlier version is in git history).

**Replaces (old numbering):** ADR 0032 (delivery hop counting), ADR 0034 (attribution
headers, no client-IP headers). Also carries ADR 0044 §6 (no trace context
on deliveries). Read them at `a576927`.

## Context

`POST /enqueue` accepts headers that the worker sends to the destination.
The first version of this ADR refused whole groups of them: the
`webhook-*` and `stafett-*` prefixes, client-address headers such as
`x-forwarded-for`, and `host` and `user-agent`. Those rules came from the
hosted relay, where a tenant's headers reached third parties under our
name.

Self-hosted, the request leaves the customer's own network, to destinations
the customer chose. The user's call (2026-11-03): the caller is in full
control of the headers, as of the payload, including signing requests
itself and making mistakes doing so.

## Decision

1. **The caller owns its headers.** Any name and value HTTP can carry is
   accepted at enqueue, as `Stafett-Header-<name>` (and `Content-Type`),
   and sent at delivery, with lower-cased names. That
   includes `authorization`, `user-agent`, `content-type`, `host`,
   `x-forwarded-*`, `webhook-*`, and `stafett-*`.
2. **Only what HTTP cannot carry is refused:**
   - framing: `content-length`, `transfer-encoding`, `connection`,
     `keep-alive`, `proxy-connection`, `te`, `upgrade`. The HTTP client
     frames the request from the body it sends;
   - a name that is not an RFC 9110 token;
   - a value with anything but visible ASCII, space, and tab. CR or LF
     would split the request;
   - at enqueue only, a name sent twice (HTTP names ignore case).
3. **Defaults fill gaps, never override.** `user-agent: Stafett/<version>`
   applies only when the caller did not set it. There is no `content-type`
   guess: the request's `Content-Type` is sent, or none is.
4. **Signing is the one override** (ADR 0003 rule 6). With signing on,
   Stafett's `webhook-id`, `webhook-timestamp`, and `webhook-signature`
   replace the caller's. With signing off, Stafett adds no `webhook-*`
   header.
5. **Refuse at enqueue, drop again at delivery.** `POST /enqueue` answers
   `422` on rule 2. The worker drops the same headers before sending, so a
   row written straight through pgqueuer cannot break a delivery.
6. **One table.** The rules live in `stafett_worker/headers.py`. The API's
   validation and the worker's filter both read it.
7. **No attribution headers and no trace context.** Stafett adds no
   `stafett-tenant`, no hop counter, and no `traceparent`.

## Consequences

- A caller can send headers that mislead its own destination, such as a
  made-up `x-forwarded-for`. That is the customer's network and the
  customer's call.
- A caller-made signature with a timestamp can expire before a late attempt
  goes out. The docs say so; the worker's own signing avoids it.
- Headers, tokens included, are stored with the job in the customer's
  database until it is delivered or removed.
- A handler that re-enqueues what it receives can loop. That is the
  customer's own load on their own database, and the docs say so.
