# 0031: Delivery contract copy leads with "typically once"

**Status:** accepted (2026-08-08)

## Decision

The delivery semantics are unchanged: at-least-once, as decided in ADR 0012.
What changes is how every public and operator-facing description leads.

Copy leads with what actually happens, in this order:

1. A job typically arrives exactly once.
2. Some failures are ambiguous: a timeout or a dropped connection after the
   request went out means Stafett cannot know whether the destination
   processed it. In that case we retry rather than risk losing the job.
3. Therefore the same job can occasionally arrive more than once, which is
   the formal at-least-once contract, and `webhook-id` is the stable
   idempotency key that makes repeats harmless.

## Canonical wording

Public pages and API descriptions adapt this block rather than invent new
phrasing:

> Deliveries typically arrive exactly once. When an attempt fails in a way
> Stafett cannot verify (a timeout, a dropped connection after the request
> went out), we retry rather than risk losing the job, so the same job can
> occasionally arrive more than once (at-least-once). Dedupe on `webhook-id`
> when repeats matter.

The term "at-least-once" stays present wherever delivery is described; tests
pin it. It moves from the headline to the parenthesis.

## Never claim exactly-once

Exactly-once delivery over HTTP push is not achievable: after an ambiguous
failure the only choices are retry (duplicates possible) or drop (loss
possible). `notes/stafett-vs-brokers.md` lists "exactly-once delivery" as a
claim that must never be made because it is false and destroys credibility.
Competitors that say "exactly-once" mean exactly-once *processing* with
consumer-side dedup; that is what the `webhook-id` key already provides.

## Relation to earlier ADRs

- **0012** (delivery outcomes and retries) is unchanged; this ADR is about
  the words, not the state machine.
- **0016** (Standard Webhooks) supplies the `webhook-id` idempotency key the
  copy now leans on.
- Nothing is superseded.
