Internal planning. Tracked in git, but not published to the docs site or
linked from the public README.

- `stafett-product-brief.md` — product scope, personas, MVP, launch
- `pgqueuer-strategy-dossier.md` — market research / competitive map
- `stafett-vs-brokers.md` — positioning vs RabbitMQ/Kafka/QStash: where
  transactional enqueue wins, where brokers genuinely do
- `dedicated-pg-scaling.md` — finding: ADR 0004's dedicated-Postgres paid
  tier does not scale; superseding ADR pending
- `hosted-pivot-risks.md` — risks of the ADR 0024 hosted pivot; lost
  differentiators, surviving use-cases, BYO-database hybrid idea
- `gdpr.md` — Stafett as a processor: what personal data the schema holds,
  the Art 9 fork, transfers, findings against the code, open items
- `abuse-and-liability.md` — can we be held accountable for what customers
  push through us: ehandelsloven safe harbours, straffeloven § 206/§ 15
  complicity, DSA and NIS2 status, and the ranked control list
- `tier1-legal-drafts.md` — draft ToS/Privacy Policy text for the pre-signup
  minimum, contact-mailbox bundling decision, cookie-consent assessment
- `data-model.md` — the storage layer: tables and relationships, ownership
  split with pgqueuer, derived status, triggers, indexes
- `domain-model.md` — the system design doc: participants and the promise
  model, use-case tables, lifecycle with per-transition triggers, C4 views,
  key design decisions, invariants, known blur, open questions. Its section
  skeleton is the template for future design docs (participants → use cases
  → runtime flow → model → state machine → decisions → questions)
- `roadmap.md` — phased build plan, plus the **Session handoff** section at the
  top that tracks current state, the open blocker, and the next action
- `decisions/` — ADRs, numbered and append-only

These files contain competitive analysis and monetization thinking. They live
in the repo so plans and code review together, which means anyone with repo
access can read them. Keep that in mind before making the repo public.

Update the Session handoff block in `roadmap.md` at the end of a working
session so the next one starts with accurate state.
