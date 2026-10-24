Internal planning. Tracked in git, but not published to the docs site or
linked from the public README.

- `roadmap.md` — current state: the **Session handoff** block at the top and
  the MVP gates
- `self-host-mvp-plan.md` — the self-hosted MVP: scope, what is out, the
  validation gate
- `self-host-model.md` — the self-hosted model: HTTP API, envelope,
  worker, operator tools, license keys, usage buckets, portal

- `self-host-epics.md` — epics E0-E8 with actions and done criteria
- `decisions/` — ADRs 0001 onward; `decisions/README.md` is the index and
  maps the deleted old 0001-0049 to their successors
- `pgqueuer-strategy-dossier.md` — market research / competitive map
  (August 2026; its MVP spec predates the pivot)
- `stafett-vs-brokers.md` — positioning vs RabbitMQ/Kafka/QStash and where
  brokers genuinely win (its transactional-enqueue claims are superseded:
  enqueue is HTTP)


Hosted-era notes were deleted on 2026-10-24: abuse and liability,
dedicated-Postgres scaling, hosted pivot risks, the domain model, the data
model, GDPR, the tier-1 legal drafts, the product brief, and the pricing
cost model. Read them at commit `a576927`.

These files contain competitive analysis and monetization thinking. They live
in the repo so plans and code review together, which means anyone with repo
access can read them. Keep that in mind before making the repo public.

Update the Session handoff block in `roadmap.md` at the end of a working
session so the next one starts with accurate state.
