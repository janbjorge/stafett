# Hosted pivot — risks and open positioning questions

**Date:** 2026-08-08
**Refers to:** ADR 0024 (hosted relay is the product), ADR 0026 (proprietary source)
**Status:** analysis, no decision. ADRs are append-only, so this lives beside them.

## The critique

"Customers depending on a hosted 3rd party" is not, by itself, the problem —
every SaaS is a 3rd-party dependency, and teams buy availability risk to shed
operational burden all the time. The argument "hosted relay = external
dependency = bad" proves too much; it would rule out Stripe and SQS.

The real issue is narrower: **ADR 0024 keeps the category but discards the
moat.** Both structural differentiators documented in our own strategy notes
assume the self-hosted model:

1. **Transactional enqueue dies.** `stafett-vs-brokers.md` calls it the
   "single most defensible advantage" — and it only works because the job row
   lives in the *customer's* Postgres, committing atomically with their
   business data. A Stafett-owned queue is a separate system, which
   reintroduces the dual-write problem. The product brief states it plainly:
   "No hosted competitor can offer this structurally, because they're a
   separate system." Hosted Stafett *is* that separate system.

2. **The sovereignty argument reverses.** The category graveyard in the
   product brief — Quirrel ($10 MRR at acquisition), Mergent (sunset 2025),
   Defer (shut down) — was the argument *for* self-hosted OSS: "Users who run
   it themselves don't depend on a vendor staying alive." Hosted Stafett joins
   exactly the cohort that keeps dying, and with ADR 0026 (proprietary source)
   there is no OSS trust story to offset it.

What remains against QStash / Cloud Tasks / Zeplo is the same feature set
(push-to-HTTP, retries, DLQ, Standard Webhooks signing, cron) differentiated
only by price, DX, and possibly EU data residency. No structural edge.

## The dependency asymmetry worth remembering

The 3rd-party dependency bites hardest on the **enqueue path**: it sits in the
customer's request path, so Stafett downtime means their signup/checkout
cannot enqueue. The **delivery path** tolerates Stafett downtime fine — retries
mask it. Self-hosted-next-to-your-Postgres made enqueue exactly as available
as the customer's own database. Hosted cannot match that.

## The use-case that survives: serverless / short-lived compute

Lambda, Vercel, and edge functions are the persona for whom the dependency
objection does not bite:

- They cannot hold poll loops or run always-on workers — *someone* must run
  the always-on piece, and the customer structurally can't.
- They are already platform-dependent head to toe; one more HTTP dependency is
  marginal cost, not a new category of risk.
- Push-to-HTTP means the *worker* can itself be a serverless route — pull
  queues (SQS) can't reach one without event-source plumbing.

This is the beachhead the product brief already named. The caveat: it is
precisely QStash's home turf, and the segment platforms absorb natively
(Vercel queues, Cloudflare Queues, Cloud Tasks) — the exact dynamic that
killed Quirrel.

## Candidate hybrid that keeps the moat

**Hosted control plane + queue in the customer's own Postgres
(bring-your-own-database).** Stafett runs the delivery machinery, dashboard,
and retries; the job table lives in the customer's database, so transactional
enqueue survives while we still sell "we run it." Structurally uncopyable by
QStash or Cloud Tasks. Precedent: Neon-style BYO-region, Prisma Pulse.
Unexplored; would need its own ADR if pursued.

## Open question ADR 0024 leaves unanswered

If hosted is the bet, the honest positioning is "QStash competitor for teams
that want X" — and X (price? residency? DX? a self-host escape hatch?) is not
yet named.
