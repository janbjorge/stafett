# Stafett — Product Brief

> **Partly current again (2026-10-24):** ADR 0050 returns to a self-hosted
> product, but enqueue is SQL inside the customer's transaction, not
> `POST /enqueue`. Scope lives in `self-host-mvp-plan.md`; §6 below is the
> old HTTP-first MVP. The personas, §8 metrics, and the kill rule still hold.

**Status:** Pre-build. Domain secured (`stafett.dev`), name provisional pending spelling test.
**Date:** August 2026
**Engine:** pgqueuer (Python, PostgreSQL, MIT)
**Companion doc:** `pgqueuer-strategy-dossier.md` — full market research, competitor detail, sourcing

---

## 1. What Stafett is

**One-liner:** POST a job, we call your URL back — reliably, with retries, on the Postgres you already run.

**Longer:** A language-agnostic HTTP task queue server. Deploy one container next to your existing PostgreSQL database. Clients enqueue work over plain HTTP; Stafett delivers each job to a caller-supplied HTTPS callback endpoint with retries, exponential backoff, HMAC signing, a dead-letter queue, and scheduling. No Redis, no broker, no per-message SaaS bill.

**Category:** self-hosted QStash / Zeplo alternative, backed by Postgres.

**Why it exists:** pgqueuer is excellent but Python-only — both enqueue and workers must be Python. That locks out every serverless, Next.js, and polyglot team. An HTTP layer removes the language constraint in one move and opens the fastest-growing demand segment.

**Relationship to pgqueuer:** Stafett is a *separate repo and separate brand* that uses pgqueuer as its internal engine. pgqueuer remains the Python library. Precedent: River split `riverqueue/river` from `riverui`; BullMQ spun out taskforce.sh. A product marketed to Next.js developers should not live inside a Python library's repo.

---

## 2. Naming and namespace status

### Decided
- **Product name:** Stafett (Norwegian: relay, as in relay race)
- **Primary domain:** `stafett.dev` — **acquired**

### Namespace availability (verified)

| Namespace | Status |
|---|---|
| PyPI `stafett` | Free |
| npm `stafett` | Free |
| GitHub `stafett` | Free |
| `stafett.dev` | **Secured** |
| `stafett.app` | Free (~325 kr/yr flat) |
| `stafett.run` / `.build` / `.tools` / `.systems` | Free |
| `stafett.org` / `.net` / `.xyz` | Free |
| `stafett.com` | **Taken** |
| `stafett.no` | **Taken** |
| `stafett.se` | **Taken** |
| `stafett.tech` | Free, but 39 kr yr 1 → **865 kr/yr after**. Avoid |
| `stafett.io` / `.sh` | **Unverified** — check via Domeneshop bulk checker |

### Naming risks on record

Recorded honestly so they're not rediscovered later:

1. **Opaque to both audiences.** To a Norwegian, *stafett* means a relay race — sport, not messaging. To an English speaker it means nothing. The earlier claim that "relay is already infrastructure vocabulary so the name reinforces the tagline" was **wrong**; the tagline carries the meaning alone. This is survivable (Inngest, Svix, Oban, Zeplo, Celery, Kafka are all meaningless on sight) but it's not a strength.
2. **Reads as "staff."** English eyes parse *staff* + *ett*. Without context this can suggest HR/staffing software.
3. **Spelling drift.** English has no `-ett` pattern (we have French `-ette`). Expect *stafette*, *staffett*, *stafet* (the Danish spelling).
4. **Stress ambiguity.** You'll say sta-FETT; Americans will say STAFF-ett.
5. **Norwegian tonal register.** Holmenkollstafetten, gym class, sports day. Judge whether it sounds like infrastructure a bank runs in production.

### Outstanding naming action

**The spelling test.** Say "Stafett" aloud to three English-speaking developers and ask them to spell it. If they land it, lock the name. If they don't, that's a real word-of-mouth signal — which matters more for OSS than for most products. Domain is bought either way; it's cheap optionality.

### SEO strategy (the River pattern)

`stafett.com` is taken, and the name explains nothing. River solved this exact problem with **riverqueue.com** plus the tagline "fast, reliable background jobs in Go." Nobody is confused about what River is.

Do the same:
- Repo description: *"HTTP job queue on Postgres — POST a job, we call your URL back."*
- README front-loaded with the terms people actually search: postgres queue, background jobs, webhook delivery, serverless, no Redis
- Consider a keyword .com: `stafettqueue.com` / `getstafett.com` (unchecked)

### Process entrypoints

No custom Stafett CLI. Run what we already ship as dependencies:

- **API:** `gunicorn stafett.app:app -k uvicorn.workers.UvicornWorker`
- **Delivery worker:** `pgq run …` (pgqueuer CLI)

Consumer-facing surface is HTTP (`POST /enqueue`, status), not a CLI.

---

## 3. Positioning

### The pitch
> *"The transactional, zero-infra background-job layer for the Postgres you already run — now callable from any language over HTTP."*

### Differentiators, ranked
1. **Transactional enqueue** — commit the job in the same transaction as your data. No dual-write drift. **No hosted competitor can offer this structurally**, because they're a separate system. This is the sharpest wedge.
2. **Self-hosted, no lock-in** — your data, your infra, no per-message bill. Durable value prop: it's about sovereignty, not a feature Vercel can absorb.
3. **Language-agnostic** — any stack that speaks HTTP.
4. **Zero new infrastructure** — no Redis, no RabbitMQ, no broker.

### Competitive map

| Who | What | How to treat them |
|---|---|---|
| **QStash** (Upstash) | HTTP queue for serverless. Cloud-only, Redis, proprietary. $1/100K messages | The direct reference point. "Self-hosted QStash on Postgres" |
| **Zeplo** | Prefix any URL with `zeplo.to/`. Cloud-only, proprietary | Same category, no named customers |
| **Spooled** | Postgres-backed jobs, retries, idempotency, DLQ, cron, workflows, per-job completion webhooks, TS/Python/Go SDKs. Launched Dec 2025 | **Closest direct competitor and moving fast.** Monitor. Their existence means the window is closing |
| **Svix / Hookdeck Outpost / Convoy** | Webhook *gateways* (event fan-out to customer endpoints) | Different job. Well-funded. **Do not fight head-on.** Reuse the delivery machinery, don't claim the category |
| **Hatchet / Inngest / Trigger.dev / DBOS** | Workflow & durable-execution platforms | Heavier category. Don't compete on DAGs |
| **River / Oban / pg-boss / Solid Queue / Procrastinate** | Language-bound Postgres queue libraries | Peers, not competitors. Stafett is the HTTP layer none of them have |

### Category graveyard — read as a warning
Quirrel (acquired by Netlify, hosted service killed within six months, $10 MRR at acquisition), Mergent (acquired by Resend, sunset July 2025), Defer (shut down). Demand for the *capability* is proven; standalone *hosted* businesses in it have repeatedly failed against platform-native features and thin margins.

**This is the argument for self-hosted OSS, not hosted SaaS.** Users who run it themselves don't depend on a vendor staying alive.

---

## 4. Who it's for

### Beachhead: serverless / Next.js / Vercel developers
Serverless and edge functions are ephemeral and time-limited — they cannot hold a poll loop. The pain, in their words: *"Your Vercel Function times out at 10 seconds. Your email needs to send. Your webhook needs to retry. You end up with a Redis queue on a $20/month droplet just to run background work."*

They already have Postgres (Supabase/Neon/RDS). Stafett puts jobs next to their data with no per-message bill.

### Secondary: low-ops startup teams (2–10 engineers) escaping the "Redis tax"
Real traffic, no dedicated infra person. *"Every additional service is another thing that can go down, run out of memory, or need a version upgrade."* Cost anchor: Redis/ElastiCache ~45→110 kr-equivalent/mo vs. ~$0.50/mo for 5GB more Postgres.

### Sharpest wedge: platform engineers needing a transactional outbox
*"Everything works great — until Kafka goes down for five minutes. Now you have orders in your database but no events published."* Stafett writes the job in the same transaction as the business data. External SaaS queues cannot do this.

### Also in scope
Polyglot teams (one queue, any language), indie hackers and solo SaaS founders, AI/LLM app builders (embedding generation, agent steps, moderation, RAG ingestion — all I/O-bound, slow, flaky), agencies (Docker drop-in per client), and compliance/data-residency teams (GDPR, HIPAA, FedRAMP — self-hostability is a genuine buying criterion).

### Anti-personas — state these publicly

| Not for | Why | Send them to |
|---|---|---|
| >10K jobs/sec sustained | Row churn, autovacuum/WAL pressure. Teams migrate off at ~2K–5K jobs/min in some reports | SQS, Pub/Sub, RabbitMQ, Kafka |
| CPU/GPU-heavy work | Needs long controlled execution; push consumers are short-lived | Trigger.dev-style dedicated workers |
| Strict multi-region | Postgres write-scaling is vertical; cross-region failover is manual | Multi-region brokers |
| Already on Kafka/Temporal | If the queue *is* your system → Kafka. Complex durable orchestration → Temporal | Kafka / Temporal |
| Latency-sensitive interactive paths | HTTP-push adds overhead | Handle synchronously |

Publishing this builds trust with the low-ops audience and deflects users who would churn.

---

## 5. What it does — the jobs users push

Ordered by how strongly the evidence supports them as adoption drivers.

1. **Outbound & inbound webhook delivery with retries** — *the #1 use case.* Stripe/GitHub/Shopify events. Thin dispatcher returns 202 instantly, enqueues, Stafett delivers to your handler with retries and HMAC verification. Providers demand fast 2xx and disable flaky endpoints.
2. **Transactional email + drip/onboarding sequences** — signup, purchase, milestone. Delayed steps ("review reminder 3 days after shipment") map directly to scheduling. Pairs naturally with Resend.
3. **Scheduled / delayed / cron jobs** — trial expiry, reminders, nightly cleanup, billing-cycle resets. pgqueuer already has cron and `execute_after`; the HTTP layer exposes them to any endpoint.
4. **Third-party API sync with rate limiting** — CRM sync, Stripe backfills. Slow, rate-limited, must not block users.
5. **Transactional outbox / event publishing after DB commit** — the differentiator. See §4.
6. **Push/SMS/Slack notifications and fan-out** — one publish → N endpoints.
7. **PDF / report / export generation, light image processing** — exceeds request timeouts. *Heavy/GPU media processing is out of scope.*
8. **LLM / AI pipeline steps** — embedding generation, agent steps, moderation, RAG ingestion.
9. **Light ETL / cache warming / data-pipeline glue** — hourly syncs, invoice parsing. *Heavy ETL is out of scope.*

---

## 6. MVP scope

### In scope — the smallest credible set

1. **`POST /enqueue`** — job with destination callback URL, payload, headers, optional delay/schedule (cron), priority, dedupe key, retry config
2. **Push delivery** — reliable HTTP POST to the caller's HTTPS callback, at-least-once
3. **Retries + exponential backoff**
4. **HMAC request signing** — implement the **Standard Webhooks** spec (authored by Svix/Twilio/Kong/Supabase; adopted by OpenAI, Anthropic, Google). Free credibility and interoperability; don't invent a scheme
5. **Dead-letter queue with replay**
6. **Scheduling** — delayed delivery and cron→HTTP
7. **Dashboard** — adapt pgqueuer's FastAPI/htmx UI. Must include DLQ inspection, requeue/replay, and **per-endpoint delivery logs with full request/response** (the thing Zeplo and Defer users valued most)
8. **One-command Docker Compose + a Fly.io deploy path** (`fly.toml` + `fly launch` / `fly deploy`)

### Explicitly cut from v1

- Multi-tenant per-tenant fairness (Hatchet's territory)
- DAGs / workflows / durable steps
- Inbound webhook gateway / ingestion (Svix/Hookdeck's territory)
- Hosted cloud service
- SSO / RBAC / enterprise
- Broker ingestion (Kafka/SQS)

*Scope creep is the documented killer of solo-maintainer infra projects. Freeze this list.*

### Ship early, cheap, high-trust

- **Document the two footguns** with copy-paste fixes (see §7)
- **OpenTelemetry** traces/metrics export (Prometheus + Logfire/Sentry already exist in pgqueuer)
- **The "when NOT to use this" page** (§4 anti-personas)

### Design constraint to honour now

**Shape the enqueue/status API to match the MCP async task lifecycle** (call-now, fetch-later; see §9). This costs nothing today and is expensive to retrofit.

---

## 7. Technical notes and honest limits

### Footguns to document prominently

**1. LISTEN/NOTIFY breaks under pgbouncer transaction pooling.**
Listeners need a stable session that transaction pooling doesn't preserve. Fix: use a separate *direct, non-pooled* connection for the listener. This is the single most common production complaint for Postgres queues and a real trap for serverless/pooled setups.

**2. Table bloat.**
High-churn job rows require autovacuum tuning. Ship recommended settings, not just a warning.

### Realistic scale

Target the **hundreds to low-thousands of jobs/sec** band, which covers the overwhelming majority of webhook/email/notification workloads.

Reference points:
- A production Postgres SKIP LOCKED queue running ~1,800 jobs/sec on a single db.r6g.xlarge, replacing RabbitMQ
- Hatchet hit the wall at ~5K tasks/sec (~25K txns/sec) and re-architected: *"a simple Postgres queue utilizing FOR UPDATE SKIP LOCKED doesn't cut it"*
- Supabase's pgmq guidance suggests external services above ~10K messages/sec sustained

**Publish your own benchmark numbers.** The standing objection to this whole category is "Postgres can't scale." Pre-empt it with measured figures and partitioning/vacuum guidance so buyers can self-select.

### Ship both push and pull

Push to caller-supplied HTTPS callbacks is the headline. Add a **pull/long-poll HTTP endpoint** for always-on backends and rate-controlled consumers. Cloudflare Queues did exactly this: start with push ("the easiest way to get started"), add pull *"where you need to carefully control how fast messages are consumed."* Widens the addressable personas at low cost.

---

## 8. Launch plan

### Sequence
- **Weeks 0–8:** build MVP to the §6 scope
- **Weeks 8–10:** launch
- **Through day 90:** measure against the metrics below

### Channels
Show HN (*"Show HN: Self-hosted QStash alternative on Postgres"*), r/nextjs, r/selfhosted, r/webdev, r/rails (the Solid Queue crowd), Lobsters, Supabase and Neon communities, PyCoders Weekly (for the pgqueuer engine).

pgqueuer's original Show HN reached the front page — that audience is reachable.

### Launch essay
Model on Brandur's River post. Lead with transactional enqueue, "no Redis," and the cost math. Frame each post around **one use case**, not a feature list.

**Have the Fly.io deploy path live at launch** so HN readers can `fly launch` in ~60 seconds. Local Docker Compose remains the primary self-host path.

### Priority tutorials

1. **"Receive Stripe webhooks and process them reliably"** — the most-demonstrated use case across every competitor. Lead with it.
2. **"Send onboarding emails from a Next.js app with no worker"** — POST on signup, delayed drip steps, delivery to a serverless route.
3. **"The transactional outbox pattern, in any language"** — showcases the one thing no hosted competitor can match.
4. *(Runner-up)* "Rate-limited third-party API sync" and "cron without a scheduler container."

### 90-day success metrics

| Metric | Target |
|---|---|
| GitHub stars | 500–1,000+ |
| Self-hosted deployments reported | 10+ |
| External contributors | 3+ |
| Docker pulls | Thousands |
| Engagement | Front-page Show HN, sustained issue/PR activity |

### Kill / pivot threshold
If after 90 days there is negligible inbound — few stars, no deployments, no issues — niche demand is unproven. **Do not build the cloud version.** Fold the HTTP layer into pgqueuer as a thin feature and refocus on the core library.

---

## 9. Fast-follows (post-validation only)

**Priority order, gated on traction:**

1. **MCP async task adapter.** The 2025-11-25 MCP spec revision added async operations — SEP-1686 (accepted) and SEP-1391 introduce a "call-now, fetch-later" task model for long-running tool calls that exceed transport timeouts. That is exactly what a durable queue implements. Pattern: MCP tool call → enqueue → return task token → agent polls or is notified. FastMCP already ships a `tasks` extension. Self-hosted "durable MCP tool execution" is emerging white space.
   *Risk: the spec is accepted but experimental; SDK support is still maturing. Don't build the product around it — just stay compatible.*
2. **Extend pgqueuer's existing MCP server** so agents can enqueue/inspect/manage jobs. Low-cost, demoable.
3. **TypeScript SDK, then Go**, wrapping the HTTP API. TS first — that's where serverless demand concentrates.
4. **Pull / long-poll endpoint** (if not already in v1).
5. **Basic job chaining / fan-out** — the #1 paid feature across River Pro, Oban Pro, Hatchet, and Inngest. Build it if workflow requests dominate the issue tracker.
6. **Batching and unique/singleton jobs** — extend pgqueuer's existing dedupe keys.
7. **Throughput benchmarks + partitioning/batched dispatch** — if users hit limits.

**MCP verdict:** fast-follow and marketing angle, not a core v1 feature. Ecosystem is real (10,000+ public servers, 97M+ monthly SDK downloads, donated to the Linux Foundation's Agentic AI Foundation in Dec 2025), but async Tasks in production are nascent.

---

## 10. Commercial path — deferred

**Do not attempt monetization in the first 90 days.** Quirrel's $10 MRR and Defer's shutdown are the cautionary data.

If traction appears, three models in order of fit for a solo maintainer:

1. **Separate commercial dashboard** *(best fit)* — BullMQ → taskforce.sh; River → River Pro/riverui. Core stays free and MIT; the paid product is a distinct artifact.
2. **Open-core Pro tier** — workflows, advanced observability/retention, multi-tenancy, priority support. Pricing anchors: ~$99/mo entry, ~$269/mo enterprise (Sidekiq). Proof it can work solo: Mike Perham, April 2023 — *"I'm closer to $10m than $1m in annual revenue now."*
3. **Managed cloud** *(highest risk)* — consumption pricing. Where Trigger.dev, Hatchet, DBOS and Inngest play. **Threshold: if a hosted MVP can't clear ~$5–10K MRR within 6–9 months, stop.**

**Never gate the core queue.**

### Signals that decide the path
- Workflow requests dominating issues → DAG engine as the first paid feature
- "Can I self-host this for my team?" inbound → paid support/dashboard tier
- >1,000 stars + >10 deployments in 90 days + hosted interest → managed beta
- Users hitting throughput limits → invest in scaling before features

---

## 11. Open decisions

| Decision | Status |
|---|---|
| Name locked? | **No** — pending the three-developer spelling test |
| CLI command | **Dropped.** API via gunicorn; worker via `pgq`. No `stf`. |
| Company name | **Deferred.** Not needed until incorporation. GitHub org can be `stafett` |
| Keyword .com (`stafettqueue.com` etc.) | Unchecked |
| `stafett.io` / `.sh` availability | Unverified |
| Buy `stafett.app` defensively? | Optional, ~325 kr/yr flat |
| `stafett.com` owner — parked or in use? | Unchecked. Use Domeneshop's *Eierinfo* link; a purchase offer may be cheap if parked |
| Trademark search (Nice classes 9 and 42) | Not done |

---

## 12. Verification debt — read before relying on anything above

**Errors made during research, corrected here:**
- "Errand is verified clear" was wrong — only the job-queue space had been checked; PyPI, npm, crates.io, GitHub and most domains were all taken, and `errand.sh` is a live self-hosted AI task-automation product.
- "`stafett.com` is free" was wrong. The DNS-based method only detected nameserver delegation, so **registered-but-parked domains appear free.** Treat every `.com` "free" result from those batches as unverified.
- The claim that "relay is already infrastructure vocabulary, so Stafett reinforces the tagline" was weak. To a Norwegian it means a relay *race*; to an English speaker, nothing. The tagline carries the meaning alone.

**Method limits:**
- RDAP has no bootstrap for `.io` and `.sh` — those results are unreliable
- Registry/package checks were point-in-time (August 2026); re-verify before committing

**Source-quality notes:**
- Customer quotes from Upstash, Inngest and Trigger.dev pages are curated vendor testimonials — directional evidence of segments, not neutral validation
- Trigger.dev's "30,000+ developers" and Inngest's ARR are company-reported
- Hacker News sentiment is genuine unsolicited developer discussion (highest authenticity here) but pseudonymous
- Competitor pricing and status shift frequently — re-verify before publishing any public comparison

---

## 13. The one thing to remember

Naming is the most procrastination-friendly part of starting a project: it feels like progress, generates endless plausible work, and costs nothing to redo. **The HTTP server doesn't exist yet. That's the actual bet.**

The domain is bought. Run the spelling test in parallel with building, not before it.
