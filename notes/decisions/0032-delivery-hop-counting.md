# 0032: Delivery hop counting blocks circular enqueue chains

**Status:** accepted (2026-08-08)

## Problem

A destination handler that enqueues from inside its delivery handler can
create a loop: job A delivers to a handler that enqueues job B to the same
handler, forever. The dangerous variant is accidental, a handler that blindly
re-enqueues or proxies what it received.

## Decision

Count hops instead of hard-dropping, so deliberate short chains (a delivery
handler enqueueing the next drip step) keep working while loops die fast.

1. **Every outbound delivery POST carries `stafett-hops: <n>`**, injected
   by `DeliveryService` next to the Standard Webhooks headers. `n` is the
   job's chain depth: 0 for a job enqueued from outside Stafett.
2. **`POST /enqueue` reads the same header.** Absent or unparsable means
   depth 0. Present means this enqueue happened inside a delivery handler
   that forwarded our header, so the new job's depth is the value plus one.
   Depth above `MAX_DELIVERY_HOPS` (3) is rejected with `422 "delivery
   chain too deep"`.
3. **The header namespace is reserved.** User-supplied forward `headers` may
   not start with `stafett-` or `webhook-` (case-insensitive, 422), so a
   client cannot spoof chain depth or forge signature headers downstream.

`MAX_DELIVERY_HOPS` is a code constant beside `MAX_PRIORITY`, not a setting;
promote it to configuration when a real chain needs more than three legs.

## Limits of the guarantee

Detection requires the handler to forward `stafett-hops` on its own
enqueue. Blind proxying, which is exactly the accidental-loop case, forwards
it. A handler that constructs a fresh enqueue without the header is
untraceable by any relay, ours or anyone's; that stays the customer's
responsibility and the docs say so.

Self-targeting (`url` pointing at our own `/enqueue`) already self-limits:
the delivery POST carries no bearer token, so it gets a 401, which is
non-retryable and goes straight to the dead-letter queue. The hop cap is the
backstop.

Schedule fires start a fresh chain at depth 0; the minute ticker is not a
delivery handler.

## Relation to earlier ADRs

- **0012** delivery outcomes unchanged; the hop header rides along.
- **0016** Standard Webhooks headers unchanged; `webhook-*` is now formally
  reserved at the enqueue boundary too.
- Nothing is superseded.
