# 0009 — Pgqueuer Owns the Delivery Loop

**Status:** accepted (2026-08-03)

## Context

Stafett is an HTTP-push delivery service, not a general message broker. Customers
enqueue work over HTTP and expose an HTTPS callback; they do not run a Stafett
worker or maintain a long-lived consumer connection.

The production worker can either:

- **A:** let pgqueuer dequeue and invoke a Stafett delivery entrypoint; or
- **B:** use pgqueuer only as storage and rebuild the worker loop in Stafett.

## Decision

Choose **A**. The `pgq run` process owns dequeueing, concurrency, heartbeats, and
job lifecycle. Its `stafett.deliver` input adapter loads the Stafett job and calls
`DeliveryService.deliver`.

Pgqueuer remains an adapter detail:

```text
customer POST /enqueue -> Stafett API -> Postgres
                                           |
                                      pgqueuer loop
                                           |
                                           v
customer callback URL <- HTTPS POST <- DeliveryService
```

The public consumption model remains outbound HTTPS push. A connected
WebSocket worker or SDK-managed consumer is not part of this decision.

Stafett owns its public job IDs and status records. Enqueueing the Stafett record
and pgqueuer job happens in one Postgres transaction. Pgqueuer's internal IDs
and models do not cross the adapter boundary.

## Consequences

- We reuse pgqueuer's proven dequeue, crash recovery, scheduling, concurrency,
  and retry machinery instead of rebuilding a broker loop.
- The worker is a pgqueuer input adapter, consistent with ADR 0007.
- Customers need only an HTTP endpoint; serverless and polyglot applications do
  not need a persistent worker process.
- Delivery remains at-least-once. Customer callbacks must be idempotent.
- Phase 2 maps Stafett's HTTP outcomes onto pgqueuer retry or terminal-failure
  signals while keeping those engine types outside the domain.
