# 0005: Header safety

**Status:** accepted (2026-10-24)

**Replaces (old numbering):** ADR 0032 (delivery hop counting), ADR 0034 (attribution
headers, no client-IP headers). Also carries ADR 0044 §6 (no trace context
on deliveries). Read them at `a576927`.

## Context

`stafett.enqueue()` accepts headers that the worker forwards verbatim to the
destination. Some header names belong to the signing scheme, and some make
claims about where a request came from. A store-and-forward queue has no
client on the other end of the connection, so a value in either group would
be forged or fiction.

The hosted relay also stamped attribution on every delivery: a hop counter
and a per-tenant fingerprint. Both answered hosted risks, loops between
tenants and abuse reports against our IP range. Self-hosted, the traffic
leaves the customer's own addresses, and a customer delivering to itself is
its own business.

## Decision

1. **Reserved prefixes.** Header names starting with `stafett-` or
   `webhook-` (case-insensitive) are rejected at enqueue. A caller cannot
   forge signature headers, and Stafett keeps a namespace for its own.
2. **Origin-describing headers are refused.** `x-forwarded-*` by prefix,
   plus `forwarded`, `x-real-ip`, `x-client-ip`, `x-originating-ip`,
   `x-cluster-client-ip`, `cf-connecting-ip`, `true-client-ip`,
   `fastly-client-ip`, `host`, and `user-agent` by exact name. Origins
   behind a trusted proxy parse these for rate limits, audit logs, and IP
   allowlists, and RFC 7239 describes a request being proxied now, which a
   queued job is not.
3. **Refuse at enqueue, strip again at delivery.** `stafett.enqueue()`
   raises on a reserved or denied name. The worker strips the same names
   before sending, so a row written by an older version cannot drain out
   unsafe.
4. **One table.** The rules live in `domain/jobs/headers.py`. The SQL
   function's list is generated from or tested against that table, so the
   two cannot drift.
5. **No attribution headers.** No `stafett-tenant` and no `stafett-hops`.
   Hop counting is dropped: it prevented loops between hosted tenants, and
   there are no tenants.
6. **No trace context on deliveries.** The worker never injects
   `traceparent` or any other propagation header into an outbound request.
   A delivery goes to an address the customer chose, and our trace ids are
   not theirs to receive.

## Consequences

- Signature headers on a delivery are always ours (ADR 0003), and no
  delivery claims a client IP.
- A new dangerous header needs one change in `headers.py`. Stored rows are
  covered by the strip at delivery.
- A handler that re-enqueues what it receives can loop. That is the
  customer's own load on their own database, and the docs say so.
