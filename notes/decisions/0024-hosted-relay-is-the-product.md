# 0024: Hosted relay is the product

**Status:** accepted (2026-08-03)

## Context

The original product brief positioned Stafett as a self-hosted HTTP queue that
customers deploy beside their own Postgres. The roadmap therefore treated a
hosted service as a deferred fast-follow.

That is not the product we intend to sell. Customers pay Stafett to own the
queue and delivery machinery for them. They should not deploy Stafett, operate
its Postgres, or run its delivery worker.

## Decision

Stafett is a hosted HTTP delivery queue:

```text
customer POST /enqueue -> api.stafett.dev -> Stafett-owned queue
                                                  |
customer callback URL <- signed HTTPS POST <------+
```

Customers enqueue jobs at `https://api.stafett.dev/enqueue` with a bearer token
and provide an HTTPS callback URL. Stafett owns persistence, retries, backoff,
Standard Webhooks signing, delivery history, dead-letter handling, and replay.
Delivery remains at-least-once, so customer callback handlers must be
idempotent.

The public website and hosted documentation lead with this model. Self-hosting
may remain possible because the code and deployment artifacts exist, but it is
not the public product or the primary value proposition.

This decision supersedes:

- the self-host-first framing in `notes/stafett-product-brief.md`
- the roadmap's "hosted SaaS" frozen non-goal
- public examples that use a customer-owned `your-stafett` host

ADR 0009's delivery loop, ADR 0012's retry policy, ADR 0016's signing contract,
and ADR 0018's control-plane architecture remain unchanged.

## Commercial and operational scope

This decision changes the product thesis, not the current implementation scope.
ADR 0004 remains the planned isolation model, and ADR 0017 remains the deferred
billing plan. Customer signup, checkout, provisioning, quotas, and shared-tier
fairness are not added by this decision.

Before any public hosted deploy, callback egress must block private and unsafe
destinations and the API must have rate limits.

## Consequences

- Public examples use `api.stafett.dev`, not `your-stafett`.
- Hosted reliability and reduced customer operations replace "your Postgres"
  and transactional enqueue as the lead pitch.
- Self-host deployment material stays internal or secondary until deliberately
  published.
- Billing can remain deferred while the hosted delivery contract is proven.
