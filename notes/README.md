Internal planning. Tracked in git, but not published to the docs site or
linked from the public README.

- `roadmap.md` — current state: the **Session handoff** block at the top and
  the MVP gates
- `self-host-mvp-plan.md` — the self-hosted MVP: scope, what is out, the
  validation gate
- `self-host-model.md` — the self-hosted model: SQL contract, envelope,
  worker, license keys, usage buckets, portal
- `self-host-epics.md` — epics E0-E8 with actions and done criteria
- `decisions/` — ADRs 0050 onward; `decisions/README.md` is the index and
  maps the deleted 0001-0049 to their successors
- `data-model.md` — the hosted storage layer; E1 rewrites it for the
  `stafett` schema
- `stafett-product-brief.md` — original product brief: personas, metrics,
  the 90-day kill rule
- `pgqueuer-strategy-dossier.md` — market research / competitive map
- `stafett-vs-brokers.md` — positioning vs RabbitMQ/Kafka/QStash: where
  transactional enqueue wins, where brokers genuinely do
- `pricing/` — the metered cost model; the price reference for the deferred
  paid version
- `gdpr.md`, `tier1-legal-drafts.md` — written for the hosted relay; E7
  rewrites them for a portal that holds emails and usage counts only

Hosted-only notes (abuse and liability, dedicated-Postgres scaling, hosted
pivot risks, the domain model) were deleted on 2026-10-24. Read them at
commit `a576927`.

These files contain competitive analysis and monetization thinking. They live
in the repo so plans and code review together, which means anyone with repo
access can read them. Keep that in mind before making the repo public.

Update the Session handoff block in `roadmap.md` at the end of a working
session so the next one starts with accurate state.
