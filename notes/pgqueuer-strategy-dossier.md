# pgqueuer — Strategy Dossier

> **Research from August 2026, kept as-is.** The market map and personas still
> inform the self-hosted direction (ADR 0001). Its MVP spec assumes HTTP
> enqueue (`POST /enqueue`); the current scope is `self-host-mvp-plan.md`.

**Subject:** Growth angles, competitive position, personas, open gaps, and MVP recommendation
**Prepared:** August 2026
**Scope:** Non-CPU-heavy async task offloading (webhooks, email, notifications, scheduled jobs, light data/AI pipeline steps)

---

## Table of contents

1. [Executive summary](#1-executive-summary)
2. [Where pgqueuer stands today](#2-where-pgqueuer-stands-today)
3. [Competitive landscape](#3-competitive-landscape)
4. [The "just use Postgres" trend](#4-the-just-use-postgres-trend--demand-and-complaints)
5. [Personas — who would use this](#5-personas--who-would-use-this)
6. [Consumer use cases — the actual jobs](#6-consumer-use-cases--the-actual-jobs)
7. [Push vs. pull — when HTTP delivery matters](#7-push-vs-pull--when-http-delivery-matters)
8. [Anti-personas — who this is not for](#8-anti-personas--who-this-is-not-for)
9. [Open gaps with occupancy assessment](#9-open-gaps-with-occupancy-assessment)
10. [The recommended MVP](#10-the-recommended-mvp)
11. [The MCP angle](#11-the-mcp-angle)
12. [Commercial paths](#12-commercial-paths)
13. [Consolidated action list](#13-consolidated-action-list)
14. [Caveats and source-quality notes](#14-caveats-and-source-quality-notes)

---

## 1. Executive summary

**The core thesis.** pgqueuer is a healthy, well-featured, single-maintainer Python library in a crowded "Postgres-as-a-queue" field. Its three structural limits are: Python-only (enqueue and workers must both be Python), no workflow/DAG engine, and no commercial path. The single highest-leverage move is to ship a **language-agnostic HTTP/REST enqueue + push-delivery server** — because it is the one thing no Python competitor offers, and it targets the fastest-growing demand segment (serverless/webhook offloading).

**The gap is real and near-empty.** A self-hosted, open-source "QStash-on-Postgres" — POST a job, we call your HTTPS endpoint back with retries, backoff, HMAC signing, and a dead-letter queue — has no established occupant. QStash and Zeplo are cloud-only and proprietary. Webhook gateways (Svix, Convoy, Hookdeck Outpost) solve a different problem. Heavier platforms (Inngest, Trigger.dev, Hatchet, DBOS) are workflow engines. The only direct claimant is Spooled (launched Dec 2025, unproven) — which signals both demand and that the window is starting to close.

**The MVP.** A new, separately-branded, Docker-deployable repo (not a feature buried inside the Python library), with eight items in scope and an explicit cut-list. Launch via Show HN + r/nextjs + the Supabase/Postgres communities with a Fly.io deploy path (`fly.toml`) live on day one.

**MCP.** Fast-follow and marketing angle, not a v1 feature. The durable opportunity is aligning the queue's API with the newly-accepted MCP async Tasks spec (SEP-1686, spec revision 2025-11-25) so the queue becomes the execution backbone for long-running MCP tool calls. Design for it now; build it after traction.

**The one-line pitch:** *"POST a job, we call your URL back — reliably, with retries, on the Postgres you already run. No Redis, no vendor lock-in."*

---

## 2. Where pgqueuer stands today

### Positioning
"Your PostgreSQL database is already a job queue." Turns Postgres into a background job processor using `LISTEN/NOTIFY` (instant dispatch) and `FOR UPDATE SKIP LOCKED` (safe concurrency). MIT-licensed, one `pip install`, no separate broker.

### Traction
- 1,453 GitHub stars, 35 forks
- ~160K monthly PyPI downloads (PyRank package data)
- Actively maintained with frequent releases through 2025–2026
- Python 3.10+; built on anyio, croniter, pydantic
- Original "Show HN: PgQueuer – Transform PostgreSQL into a Job Queue" reached the HN front page

### Existing feature set (already strong)
| Capability | Status |
|---|---|
| Transactional enqueue | Yes — commit job in same transaction as data |
| Per-entrypoint concurrency + rate limiting | Yes |
| Cron-style recurring jobs, `execute_after` deferral | Yes |
| DB-level retries (`RetryRequested`) surviving crashes | Yes |
| Priorities | Yes |
| Dedupe keys with `on_conflict` | Yes |
| Prometheus metrics, Logfire/Sentry tracing | Yes |
| Web dashboard (`pgq web`, FastAPI + htmx) | Yes — backlog age, throughput, duration percentiles, failures/tracebacks, worker liveness |
| In-memory driver for tests | Yes |
| Named-schema support | Yes |
| MCP server for AI introspection | Yes (basic) |
| CLI (`pgq run`, `pgq sql`) | Yes |

### Gaps versus what users of comparable tools expect
1. **Python-only** — the biggest ceiling. Enqueue and workers must both be Python, making every polyglot, Next.js, or serverless team unreachable.
2. **No workflow / DAG / fan-out / chaining engine** — the exact feature River Pro, Oban Pro, Hatchet, and Inngest all monetize.
3. **No HTTP/REST interface** — cannot enqueue over HTTP or deliver to arbitrary endpoints.
4. **No managed/hosted option.**
5. **No SDKs in other languages.**
6. **Inherits Postgres LISTEN/NOTIFY limitations under connection poolers.**

---

## 3. Competitive landscape

### 3.1 Postgres-backed queues by ecosystem

**River (Go)** — Open-source core plus **River Pro** (paid, distributed as a private Go module): workflows (DAGs, fan-out/fan-in), sequences (ordered execution), global concurrency limits, encrypted jobs, durable periodic jobs, dead-letter queue, commercial support. River UI is an embeddable Go module. Explicitly modeled on the Sidekiq/Oban sustainability playbook — *"Projects like Sidekiq and Oban have provided tremendous inspiration for River Pro."*

**Oban (Elixir)** — Open-source core plus **Oban Pro** (commercial): Workflows, Smart engine (global concurrency, rate limiting, burst mode), decorators, signals, chaining, partitioning. Now also ships a **Python** Pro package (encrypted source tied to a license key, 30-day tokens). Community support on Elixir Forum; Pro adds email/Slack/video support.

**pg-boss / Graphile Worker (Node)** — pg-boss is "queueing jobs in Postgres from Node.js"; Graphile Worker is a high-performance Postgres job queue for Node. Both are OSS libraries with no strong commercial arm.

**Solid Queue (Rails 8 default)** — DB-backed Active Job backend using SKIP LOCKED polling. Delayed jobs, priorities, bulk enqueue, concurrency limits, recurring jobs, Mission Control dashboard. **Became the Rails 8 default, displacing Redis for most apps** — the single biggest mainstream validation of "just use your database." Per Rails GitHub issue #50442, the design goal was that Solid Queue *"enables someone to run jobs in production without either additional dependencies (like Redis)... The user should not have to do any configuration whatsoever."*

**GoodJob (Rails)** — Postgres-backed, uses LISTEN/NOTIFY (lower latency than Solid Queue's polling), richer feature set; the most feature-rich Postgres option for Rails.

**PGMQ (Tembo)** — SQS-like message queue as a Postgres extension, PostgreSQL-licensed. **Adopted by Supabase Queues**, launched during Launch Week 13 (Dec 2–6, 2024) as "a Postgres-native, durable Message Queue with guaranteed delivery... built on the pgmq extension by the team at Tembo" — exactly-once-within-visibility delivery, dashboard, RLS, and PostgREST/client-library access (messages can be sent from browser/mobile over HTTP). Also used by pgflow and Sprinters.

**Procrastinate (Python)** — Closest direct competitor. Postgres-based Python task queue, sync + async, Django integration, periodic tasks, retries, locks, priorities. Actively seeking additional maintainers.

**General Python task queues** — Celery (25.8K stars, feature-rich but requires a Redis/RabbitMQ broker; widely criticized as heavy and semi-abandoned), Dramatiq (fast, simple; a third-party `dramatiq-pg` exists), RQ (simple, Redis), arq (async, Redis), taskiq (async-first, type hints, FastAPI-friendly), SAQ, Huey. **None of the mainstream ones are Postgres-native by default** — that is pgqueuer's and Procrastinate's differentiation.

**Hatchet (YC W24)** — Postgres-backed distributed task queue + orchestration. MIT core + managed cloud + enterprise. SDKs in Python/TypeScript/Go. Grew from ~20K tasks/month at launch to >20K tasks/minute (>1B/month). Positions on workflows/DAGs, per-tenant fairness, concurrency, observability, and AI-agent orchestration. **Notably hit a scaling wall** — a co-founder on Hacker News: *"every task in Hatchet corresponds to at minimum 5 Postgres transactions and we would see bursts on Hatchet Cloud instances to over 5k tasks/second, which corresponds to roughly 25k transactions/second,"* at which point *"a simple Postgres queue utilizing FOR UPDATE SKIP LOCKED doesn't cut it."*

**Windmill** — Open-source developer platform / workflow engine (scripts → workflows), self-hostable + cloud.

**Temporal** — Durable execution heavyweight; not Postgres-queue-native. Enterprise workflow orchestration, a different and heavier category.

### 3.2 HTTP-push / hosted async services

| Service | Model | Pricing anchors | Status |
|---|---|---|---|
| **Upstash QStash** | HTTP message queue/scheduler for serverless; publish via POST; retries with exponential backoff, delays, cron, DLQ, callbacks | $1 per 100K messages (each *delivery attempt* billed); free tier 500/day (later raised to ~1,000/day soft limit); fixed plans from $180/mo | Active, proprietary, cloud-only |
| **Inngest** | Event-driven durable functions; step functions, fan-out, sleeps, debounce, concurrency/rate limiting | 50K/25K free runs; Pro ~$25/mo + ~$0.40/1K executions | Active; $34M raised total incl. $21M Series A led by Notable Capital (Sep 2025); ~$2.5M ARR est. late 2024 |
| **Trigger.dev** | Open-source (Apache 2.0), self-hostable + cloud; long-running jobs, checkpointing, waitpoints (human-in-the-loop) | Free tier 5K runs | Active; $16M Series A led by Standard Capital (Dec 2025), ~$20M total; reports 30,000+ developers |
| **Zeplo** | "Add retry, delay, queue and schedule to your HTTP requests" — prefix any URL with `zeplo.to/` | $12–$1,500/mo | Active, proprietary, cloud-only; no publicly named customers |
| **Google Cloud Tasks** | HTTP-target tasks, BufferTask | Usage-based | Active |
| **AWS SQS + EventBridge Scheduler** | Hyperscaler primitives | EventBridge Scheduler: 14M free invocations/mo, then $1/M | Active |
| **Cloudflare Queues** | Push consumers (Workers) + HTTP pull consumers | Free plan up to 10K ops/day; then $0.40/M ops (a message ≈ 3 ops) | Active |
| **Quirrel** | Serverless job queue for Next.js, MIT | — | **Acquired by Netlify (Feb 1, 2022); hosted service ended ~Aug 1, 2022** |
| **Mergent** | YC S21, serverless background jobs, 99.995% uptime | — | **Acquired by Resend (announced Apr 2025, sunset Jul 28, 2025)** |
| **Defer** | Zero-infra Node background jobs | — | **Shut down** |

**What the exits mean.** Two acquisitions and one shutdown in this exact category. Demand for the *capability* is proven; standalone *hosted* businesses in it have struggled against platform-native features and thin margins. Quirrel founder Simon Knott's retrospective is the key text: *"Without a hosted version of Quirrel, I do think that the central value proposition doesn't hold anymore... there's new hosted offerings like Inngest, that do all of the advanced stuff that Quirrel did, plus more."* Before the acquisition he reported in "Quirrel Newsletter #1": *"There's one paying customer, putting Quirrel at a MRR of 10$."*

**This paradoxically strengthens the self-hosted OSS case:** users who run it themselves don't depend on a vendor staying alive.

### 3.3 Webhook gateways (adjacent, well-defended)

- **Svix** — MIT open-core, ~$13.1M raised across three rounds (YC + Aleph pre-seed, a16z-led Series A). Authored the **Standard Webhooks** spec with Twilio/Kong/Supabase; adopted by OpenAI, Anthropic, Google.
- **Hookdeck Outpost** — Apache-2.0, Go, reached v1.0 GA in 2026, ships an MCP server.
- **Convoy** — Go, Postgres-backed, moved to Elastic License v2.0 (source-available, not true OSS). Its "Transactional Outbox: How to reliably generate webhook events" post uses `FOR UPDATE SKIP LOCKED` on a Postgres outbox table feeding webhook delivery — directly relevant prior art. **Activity status is contested:** Svix's 2026 comparison claims "the company behind Convoy essentially wound down, so the project is now maintained as a side project"; Hook0's competing 2026 page disputes this, claiming Convoy still ships "2 to 3 releases per month (v26.6.2 landed in July 2026)." Both are vendor-marketing sources — treat with caution.

### 3.4 Durable execution ("poor man's Temporal")

- **DBOS** — Durable execution library on Postgres, polyglot. Founded by Michael Stonebraker and Matei Zaharia; $8.5M seed (2024).
- **Restate**, **Resonate** — durable execution runtimes.
- **Absurd** (Armin Ronacher) — minimalist Postgres durable-execution shipped as a SQL file. Thesis: *"durable workflows are absurdly simple, but have been overcomplicated."* Evidence of appetite for minimalism.
- **pgflow** — Supabase-native workflow engine on pgmq.

### 3.5 Who monetizes, and how

Two proven patterns:

**(a) Open-core with paid proprietary add-ons** — Sidekiq Pro/Enterprise, River Pro, Oban Pro. **Sidekiq is the standout proof that a solo maintainer can bootstrap an OSS job queue to multi-million revenue.** Sidekiq Pro is $99/mo, Enterprise starts at $269/mo. Mike Perham reported approaching $3M revenue at Open Core Summit 2020, and stated verbatim on Hacker News in April 2023: *"I'm closer to $10m than $1m in annual revenue now"* — running the business solo.

**(b) Open-core plus managed cloud** — Hatchet, Trigger.dev, DBOS, Inngest. Higher upside, VC-scale costs, and the category's hosted graveyard (Quirrel, Mergent, Defer) is a warning.

**(c) Separate commercial dashboard** — BullMQ spun out **taskforce.sh** as a distinct paid product; River split `riverqueue/river` (library) from `riverui` (dashboard) and keeps River Pro separate.

---

## 4. The "just use Postgres" trend — demand and complaints

### Why the trend is real
SKIP LOCKED (Postgres 9.5) was introduced specifically for queue use cases; PostgreSQL hackers noted it is useful for *"any application which needs queueing behavior (a large plurality, if not a majority, of applications)."* Rails 8 making Solid Queue the default and Supabase shipping Queues are the two biggest institutional validations. The blog genre ("Postgres as a queue", SKIP LOCKED walkthroughs) is prolific across Hacker News, Dev.to, and personal blogs.

### Cited advantages
- One fewer moving part (no Redis/RabbitMQ/Kafka)
- ACID + transactional enqueue — no dual-write drift
- Familiar tooling; debuggable with plain SQL
- Cost: one dev documented Redis/ElastiCache at ~$45/mo (2GB) growing to ~$110/mo (5GB) vs. adding 5GB to an existing Postgres at ~$0.50/mo

### Representative sentiment
- HN user *matsemann* on the "Choose Postgres queue technology" thread: *"compared to our rabbit setup where I work now, it was dead stable. No losing tasks or extra engineering effort on maintaining yet another piece of tech. Our rabbit cluster acting up has led to multiple disasters lately."*
- Shayan (Shay), founder of UserJot, who runs core data + job queue (pg-boss) + vector search + KV all on Postgres: *"Every external service you add—Redis, BullMQ, Pinecone, SQS—introduces complexity, maintenance, and potential points of failure."* His rule: *"Don't solve problems you don't have."* On pg-boss: *"No Redis. Fewer moving parts. Easy to debug. And if your volume increases dramatically? You can always add Redis back later—when you actually have that problem."*
- On the Redis operational tax: *"Every additional service is another thing that can go down, run out of memory, or need a version upgrade. In Docker Compose deployments... it's another container, another volume, another health check."*
- A production account: a Postgres SKIP LOCKED queue running *"about 1,800 jobs per second on a single db.r6g.xlarge,"* replacing RabbitMQ for invoice emails, Stripe webhook retries, and export PDFs.

### Recurring complaints and limitations
1. **LISTEN/NOTIFY breaks under pgbouncer transaction pooling** — listeners need a stable session that transaction pooling doesn't preserve. Standard fix: a separate direct (non-pooled) connection for the listener. A genuine footgun for serverless/pooled setups.
2. **Throughput ceiling** — SKIP LOCKED queues scale to low thousands of jobs/sec on a single node. Hatchet publicly hit the wall (~25K txns/sec) and re-architected. One HN team migrated Graphile Worker → Redis+BullMQ at ~2K–5K jobs/min because "our bottleneck was Postgres performance."
3. **Table bloat** — high-churn job rows require autovacuum tuning.
4. **Not for extreme scale** — Supabase's self-hosted pgmq guidance suggests external services (SQS, Pub/Sub, RabbitMQ) above ~10K messages/sec sustained. Multi-region is manual.

**The rule of thumb from the Postgres-vs-Kafka debate:** *"use Postgres when the queue supports your system. Use Kafka when the queue is your system."*

---

## 5. Personas — who would use this

### Persona A — Serverless / Next.js / Vercel & edge developers **(the beachhead)**
Serverless and edge functions are ephemeral and time-limited, so they cannot run a worker holding a queue connection. A dev.to writeup captures it: *"Your Vercel Function times out at 10 seconds. Your email needs to send. Your webhook needs to retry. You end up with a Redis queue on a $20/month droplet just to run background work."* QStash's counter-pitch — *"No persistent connection. No worker process. No Redis to manage"* — is exactly what this persona buys.

- **Why HTTP push:** they physically cannot poll.
- **Why self-hosted-on-Postgres:** they already have Supabase/Neon/RDS; jobs live next to their data, no per-message bill.
- **Otherwise uses:** QStash, Inngest, Vercel Cron, or a hacked-together droplet.

### Persona B — Indie hackers & solo SaaS founders
Cost- and ops-sensitive; want one stack. The "Postgres is all you need" ethos dominates. Wants a Docker-deployable queue server they run once and forget.
- **Otherwise uses:** pg-boss, a cron hack, or QStash's free tier.

### Persona C — Small startup teams (2–10 engineers) escaping the "Redis tax"
Real traffic, no dedicated infra person. Every extra service is another on-call surface. Cost math and operational simplicity both argue for reusing Postgres.
- **Otherwise uses:** Redis + BullMQ/Sidekiq/Celery, or SQS.

### Persona D — Polyglot teams wanting one queue across languages
HTTP-push is inherently language-agnostic: *"Any endpoint that accepts HTTP requests can be a consumer. This makes QStash language and platform agnostic in a way that traditional queues are not."* Cloudflare added HTTP pull consumers precisely for *"when the processor cannot be a Worker: message processing runs on Kubernetes, your consumer is a Go binary that won't transpile to JavaScript."*
- A Postgres-backed HTTP server lets a Python enqueuer trigger a Go, Node, or Ruby endpoint with no shared SDK.

### Persona E — Platform/infra engineers needing a transactional outbox **(sharpest wedge)**
The outbox pattern writes the job in the SAME transaction as the business data, eliminating dual-write: *"Everything works great—until Kafka goes down for five minutes. Now you have orders in your database but no events published."*
- **This is pgqueuer's structural superpower.** External SaaS queues literally cannot offer it — they're a separate system. Prior art: Convoy's "Transactional Outbox: How to reliably generate webhook events."

### Persona F — AI/LLM app builders
Large and fast-growing. Vendor-published testimonials:
- Cohere (via Inngest): *"Inngest completely transformed how we handle AI orchestration at Cohere. Its intuitive developer experience, built-in multi-tenant concurrency, and flow control allowed us to scale without the complexity of other tools."*
- David Zhang, CEO/co-founder of Aomni: *"For anyone who is building multi-step AI agents... I highly recommend building it on top of Inngest's job queue orchestration framework, the traceability it provides out of the box is super useful, plus you get timeouts & retries for free."*
- Trigger.dev cites Tierly (10+ AI models per pricing-analysis run), Huntr (internal LLM agents), MagicSchool, Icon.com; claims "hundreds of millions of agents each month by over 30,000 developers."
- QStash integrates with Helicone for async LLM calls *"to overcome timeout limitations."*
- **Why it fits:** embedding generation, agent steps, moderation, RAG ingestion are I/O-bound, slow, and flaky — must be offloaded and retried.

### Persona G — Agencies building client apps
Want a repeatable Docker drop-in per client, no per-client SaaS bills.

### Persona H — Compliance / data-residency teams
Must keep data on their own infrastructure — *"Whether it's GDPR requirements in Europe, HIPAA in healthcare, or simply the need to guarantee where your data lives."* GovSignals runs a *"dual cloud/self-hosted FedRAMP High deployment"* via Trigger.dev — evidence that self-hostability is a real buying criterion at the regulated end.

### Named adopters in the category (for pattern-matching)
QStash: Humata, Navattic, Zapier, Streamlined. Inngest/Trigger.dev: Midday, Aomni, SoundCloud, GitBook, Cohere, GovSignals, Tierly, Huntr, Tripadvisor. **Skew: AI SaaS, dev-tools, fintech SaaS, indie/solo products — small-to-mid engineering teams.**

---

## 6. Consumer use cases — the actual jobs

### 6.1 Outbound & inbound webhook delivery with retries — **the #1 use case**
- **Trigger:** incoming Stripe/GitHub/Shopify event, or an internal event needing reliable fan-out.
- **Why offloaded:** providers demand a fast 2xx and disable flaky endpoints.
- **Canonical example (Zeplo):** point Stripe's webhook URL at the queue — *"Stripe gets an immediate 202 Accepted — no timeout risk... If your function fails, Zeplo retries with exponential backoff."*
- **Volume/latency:** low-to-moderate, latency-tolerant.

### 6.2 Transactional email + drip/onboarding sequences
- **Trigger:** signup, purchase, milestone.
- QStash's launch example is decoupling `newPurchase` from `sendEmail`. Resend acquired Mergent recommending *"existing Mergent users migrate to Resend for email scheduling use cases, and Inngest for other background job and queueing use cases."*
- Delayed steps ("send a review reminder 3 days after shipment") map directly to scheduling.

### 6.3 Scheduled / delayed / cron jobs
Trial expiry, reminders, nightly cleanup, billing-cycle resets. QStash docs: *"Create a schedule... that runs every hour and calls a Next.js serverless function"*; *"Once a month, reset database entries to start a new billing cycle."* **pgqueuer already has cron and `execute_after`** — a push server exposes these to any HTTP endpoint.

### 6.4 Third-party API sync with rate limiting
CRM sync, Stripe backfills. Cloud Tasks: *"you have a third party API which has a limit of how many requests per second... you can easily control execution rate."* Streamlined uses QStash flow control to coordinate HighLevel CRM webhooks and bulk syncs — founder Adam Skjervold: *"Upstash was the only platform that let us coordinate real-time webhooks, background jobs, and bulk syncs under shared rate limits, without artificial concurrency ceilings or compute lock-in."*

### 6.5 Push / SMS / Slack notifications & fan-out
QStash: *"Fanning out alerts to Slack, email, Opsgenie."* One publish → N endpoints.

### 6.6 PDF / report / export generation, light image processing
Classic "generating reports, processing files" work; exceeds request timeouts. *(Heavy/GPU media processing is an anti-fit — see §8.)*

### 6.7 Transactional outbox / event publishing after DB commit
Write the event to Postgres in-transaction; the push server delivers it downstream with retries. See Persona E.

### 6.8 LLM / AI pipeline steps
Embedding generation, agent steps, moderation, RAG ingestion — offloaded to escape function timeouts and get retries on flaky model APIs.

### 6.9 Data-pipeline glue / cache warming / light ETL
Midday uses Trigger.dev for hourly bank-transaction sync (Plaid/GoCardless/Teller) and invoice-email parsing. Trigger.dev users cite *"ETL processes to sync data across multiple databases."* Fits "light data processing"; heavy ETL does not.

---

## 7. Push vs. pull — when HTTP delivery matters

**Push-to-endpoint is specifically needed when:**
- **The consumer is serverless/edge** and cannot hold a poll loop (Vercel, Cloudflare Workers, Lambda, Netlify). *The defining case.*
- **Low-ops teams** don't want to run and monitor a worker process at all — the push server calls their existing HTTP API.
- **Polyglot / non-JS consumers** — any language serving HTTP can consume, no SDK required.
- **You already have an HTTP API.** Zeplo's framing: *"You already have a HTTPS API, so creating a second interface and API for every service and method to make it asynchronous adds duplication and complexity. The consumer service no longer needs to know whether it will be called async or sync."*

**Pull workers remain fine (often better) when** you run an always-on backend (Django/Rails/Node service, Kubernetes deployment), where a worker polling `FOR UPDATE SKIP LOCKED` is simple and low-latency.

**Cloudflare's own guidance** is the model: start with push ("the easiest way to get started"); use pull *"if you need to consume messages from existing infrastructure outside of Workers, and/or where you need to carefully control how fast messages are consumed."*

> **Design implication:** ship both. Push to caller-supplied HTTPS callbacks as the headline feature; a pull/long-poll HTTP endpoint for always-on and rate-controlled consumers. This widens addressable personas at low cost.

---

## 8. Anti-personas — who this is not for

State these honestly in the docs; it builds trust and deflects users who would churn.

| Anti-persona | Why it doesn't fit | Where they should go |
|---|---|---|
| **>10K jobs/sec sustained** | Row churn, autovacuum/WAL pressure. Teams migrate off at surprisingly modest volumes (~2K–5K jobs/min in one reported case) | SQS, Pub/Sub, RabbitMQ, Kafka |
| **CPU/GPU-heavy work** (video transcode, model training, large image processing) | Needs dedicated compute with long controlled execution; HTTP-push consumers are short-lived. Even QStash reviewers flag it as *"not ideal for... latency-sensitive workloads (HTTP overhead)"* | Trigger.dev-style dedicated workers, real batch systems |
| **Strict multi-region / global low-latency** | Postgres write-scaling is vertical; cross-region replication/failover is manual. Dagster's team explicitly listed *"We don't support multiple regions"* as a known limitation of their Postgres event queue | Multi-region brokers |
| **Already on Kafka or Temporal** | If "the queue *is* your system" (high fan-out streaming, replay, event sourcing) → Kafka. Complex durable multi-step orchestration with signals/timers → Temporal or Inngest | Kafka / Temporal |
| **Latency-sensitive interactive paths** | HTTP-push adds overhead and cold-start latency | Synchronous handling |

---

## 9. Open gaps with occupancy assessment

Ranked by winnability for a solo maintainer.

### GAP A — Self-hosted OSS "QStash-on-Postgres" HTTP push-to-callback queue
**Status: OPEN. WINNABLE. HIGHEST PRIORITY.**
- **Occupancy:** QStash (cloud-only, Redis, proprietary — its only OSS artifacts are client SDKs and a local dev server explicitly *"for development and testing purposes"*); Zeplo (cloud-only, proprietary); **Spooled** (launched Dec 23, 2025, Rust + Postgres + Redis, unproven and early); `eokoe/http-callback-service` (obscure, auth-less hobby project). Convoy/Svix/Hookdeck are webhook *gateways*, not general job-callback queues.
- **Why pgqueuer can win:** it already has the hard Postgres primitives (LISTEN/NOTIFY, SKIP LOCKED, retries, priorities, cron, rate limiting, dashboard). Wrapping these in a language-agnostic HTTP service is a modest, well-scoped build. The pitch is crisp.
- **Urgency note:** Spooled's existence signals both demand and a closing window.

### GAP B — Outbound webhook delivery infrastructure
**Status: TAKEN. Do not enter head-on.**
- Svix (funded, open-core, authored Standard Webhooks), Hookdeck Outpost (Apache-2.0, GA v1.0, MCP server), Convoy (contested activity, Elastic License).
- **Verdict:** not winnable head-to-head. *But:* the QStash-style queue reuses the same delivery machinery (retries, HMAC, DLQ) — offer a lightweight subset as a feature without claiming the category.

### GAP C — Transactional outbox as a turnkey product
**Status: PARTIALLY OPEN but too narrow.**
- Mostly patterns and libraries, not products. River and pgqueuer both already deliver transactional enqueue.
- **Verdict:** too thin as a standalone MVP and hard to monetize. **Fold into positioning as the flagship differentiator.**

### GAP D — Durable-execution-lite ("poor man's Temporal")
**Status: TAKEN / CONTESTED.**
- DBOS (funded, polyglot), Inngest, Restate, Absurd. Absurd's minimalism shows appetite, but it's a library/checkpointing paradigm overlapping DBOS heavily.
- **Verdict:** avoid as primary positioning. A "durable steps" fast-follow is possible, not the wedge.

### GAP E — Queue for AI agents / durable agent execution
**Status: TAKEN / HYPED / CONTESTED.**
- Hatchet, Inngest AgentKit, Trigger.dev, Cloudflare Workflows/Durable Objects. Loud and VC-funded.
- **Verdict:** don't lead with this. Serve it as infrastructure via the HTTP queue + MCP async tasks.

### GAP F — MCP-native async task infrastructure ("durable MCP tool execution")
**Status: EMERGING / OPEN-ISH.**
- Cloudflare (MCP + Durable Objects + Queues), FastMCP (`tasks` extension), Temporal/Inngest MCP demos. Spec is new (SEP-1686); few turnkey self-hosted options.
- **Verdict:** promising FAST-FOLLOW, not v1. See §11.

### GAP G — Marketplace / ecosystem distribution
**Status: OPEN as a CHANNEL, not a product.**
- Supabase pushes its own Queues/pgflow; Vercel/Railway marketplaces have templates but no dominant "self-hosted Postgres HTTP queue" one-click. Fly.io is a strong fit for a solo-maintainer Docker app + optional Fly Postgres.
- **Verdict:** use as a launch tactic (Compose locally + `fly launch` for a public demo), not a standalone bet.

### GAP H — Multi-tenant fairness, human-in-the-loop, email-sequence infra, cron-as-a-service
**Status: MIXED.**
- Per-tenant fairness: Hatchet does it well, hard for a solo maintainer. Human-in-the-loop: Trigger.dev/Inngest waitpoints cover it. **Scheduled HTTP calls (cron-as-a-service, healthchecks.io adjacency): partially open — and actually a natural sub-feature of GAP A**, since QStash also does cron→HTTP.
- **Verdict:** fold scheduled-HTTP into GAP A; skip the rest for v1.

---

## 10. The recommended MVP

### The decision: a NEW, separately-branded repo

**Not** a feature buried inside the Python library. Evidence: River split `riverqueue/river` (library) from `riverui` (dashboard) and keeps River Pro separate; BullMQ spun out taskforce.sh as a distinct commercial product. **A language-agnostic HTTP product marketed to Next.js/serverless developers should not live inside a Python library's repo — the Python framing caps the addressable audience.** Keep pgqueuer as the Python engine; ship the server as its own project that happens to use pgqueuer internally.

### MVP scope — the smallest credible set (8 items)

1. **`POST /enqueue`** — accept a job with destination callback URL, payload, headers, optional delay/schedule (cron)
2. **Push delivery** — reliable HTTP POST to the caller's HTTPS callback, at-least-once
3. **Retries + exponential backoff**
4. **HMAC request signing** — align with the **Standard Webhooks** spec (authored by Svix/Twilio/Kong/Supabase, adopted by OpenAI/Anthropic/Google) for free credibility and interoperability
5. **Dead-letter queue with replay**
6. **Scheduling / delayed delivery / cron→HTTP**
7. **The existing FastAPI/htmx dashboard**, adapted — DLQ inspection, requeue/replay, per-endpoint delivery logs with full request/response (the thing Zeplo/Defer users valued most)
8. **One-command Docker Compose + a Fly.io deploy path** (`fly.toml` + `fly launch` / `fly deploy`)

### Explicit cut-list for v1

- Multi-tenant per-tenant fairness
- DAGs / workflows / durable steps
- Inbound webhook gateway / ingestion
- A hosted cloud service
- SSO / RBAC / enterprise features
- Broad message-broker ingestion (Kafka/SQS)

*These are where Svix/Hookdeck/Hatchet already win, and where scope creep kills solo projects.*

### Also ship early (cheap, high-trust)

- **Document the two footguns** with copy-paste fixes: pgbouncer + LISTEN/NOTIFY (use a direct non-pooled connection for the listener), and table bloat/autovacuum tuning
- **OpenTelemetry** traces/metrics export (you already have Prometheus + Logfire/Sentry)
- **An honest "when NOT to use this" page** (§8)

### Launch plan

- **Channels:** Show HN (*"Show HN: Self-hosted QStash alternative on Postgres"*), r/nextjs, r/selfhosted, r/webdev, r/rails (the Solid Queue crowd), Lobsters, the Supabase/Neon communities, PyCoders Weekly (for the Python engine)
- **Launch essay** modeled on Brandur's River post: lead with transactional enqueue + "no Redis" + the cost math (~$45→$110/mo Redis vs. ~$0.50/mo Postgres)
- **Fly.io deploy path live at launch** so HN readers can `fly launch` in ~60 seconds
- **Frame every post around one use case**, not a feature list

### Priority tutorials / example apps

1. **"Receive Stripe webhooks and process them reliably"** — thin dispatcher returns 202 instantly, enqueues, push server delivers to your handler with retries + HMAC + DLQ. *The most-demonstrated use case across all competitors; lead with it.*
2. **"Send onboarding emails from a Next.js app with no worker"** — POST /enqueue on signup, delayed drip steps (day 1, day 3), push delivery to a serverless route. Pairs naturally with Resend.
3. **"The outbox pattern in any language"** — enqueue an event in the same transaction as your business write; push server delivers downstream with retries. *Showcases the differentiator no hosted competitor can match.*
4. *(Runner-up)* "Rate-limited third-party API sync" and "cron without a scheduler container" — both map to features pgqueuer already has.

### 90-day success metrics

| Metric | Target |
|---|---|
| GitHub stars | 500–1,000+ (Hatchet/River-tier launches clear this) |
| Self-hosted deployments reported | 10+ |
| External contributors | 3+ |
| Docker image pulls | Thousands |
| Engagement | Front-page Show HN + sustained issue/PR activity |

**Kill/pivot threshold:** if after 90 days there is negligible inbound (few stars, no deployments, no issues), niche demand is unproven — **do not build the cloud version.** Treat the HTTP layer as a thin pgqueuer feature and refocus on the core library.

### Launch-playbook lessons from comparable projects

- **Hatchet** launched a tight MVP (retries, timeouts, cron, dependent tasks, gRPC). Per its Show HN v1 post: *"In the first month after launching, we processed about 20k tasks on the platform — today, we're processing over 20k tasks per minute (>1 billion per month)."*
- **River** launched with a clean generics-based API and **transactional enqueueing as the core pitch**, later splitting the UI out.
- **Trigger.dev** pivoted painfully from v2 (ran inside your serverless functions, hit timeouts) to v3 (own infrastructure). **Lesson: pick an execution model you won't have to rip out.**
- **Quirrel** — the solo cautionary tale. $10 MRR, acquired, hosted service killed within six months. **Lesson: the value proposition must survive platforms shipping the feature natively.** "Self-hosted, no lock-in, your Postgres" is durable precisely because it's about sovereignty, not a feature Vercel can replicate.

### Solo-maintainer failure modes and mitigations

| Failure mode | Mitigation |
|---|---|
| Scope creep (Trigger.dev's v2→v3 rewrite) | Freeze the cut-list. Resist DAGs/multi-tenancy until demand proves out |
| Value-prop erosion (Quirrel) | Anchor on self-hosting/sovereignty, not a feature platforms can absorb |
| Burnout / monetization pressure | **No cloud or monetization play in the first 90 days.** If traction appears, monetize via a separate commercial dashboard or hosted option (BullMQ/River pattern) |
| Free-rider problem | MIT core + optional paid dashboard/support later. Never gate the core queue |

---

## 11. The MCP angle

### Verdict: **fast-follow and marketing angle, not a core v1 feature.**

### Ecosystem state (why it's worth designing for)
- Per Anthropic's Dec 9, 2025 announcement, MCP was donated to the **Linux Foundation's Agentic AI Foundation** (co-founded with Block and OpenAI), with *"more than 10,000 active public MCP servers"* and *"97M+ monthly SDK downloads across Python and TypeScript."*
- Per Digital Applied's May 24, 2026 pull from the official MCP Registry API: **9,652 latest server records and 28,959 server/version records.**
- **Crucially, the 2025-11-25 spec revision added async operations.** SEP-1686 (accepted) and SEP-1391 introduce a **"call-now, fetch-later" task model** for long-running tool calls that exceed transport/host timeouts — *exactly what a durable queue implements.* FastMCP already ships a `tasks` extension.

### Three opportunities, ranked

**1. (Best — fast-follow) The queue as durable backbone for long-running MCP tool calls.**
Pattern: MCP tool call → enqueue → return task token immediately → agent polls or gets notified on completion. A self-hosted, Postgres-backed "durable MCP tool execution" layer is emerging white space adjacent to GAP A. **This is the strongest strategic reason to shape the HTTP queue's API to match MCP task semantics from day one — the option costs nothing now and is expensive to retrofit.**

**2. (Cheap — do early) Expand pgqueuer's existing MCP server** so agents can enqueue/inspect/manage jobs (agent-driven ops). pgqueuer already ships a basic MCP server; extending it to enqueue/inspect is low-cost and demoable.

**3. (Marketing — gimmick risk) An MCP server for the HTTP queue** so any agent (Claude, Cursor, ChatGPT) can push work to your queue. Good for a launch demo and HN attention; real production usage of "MCP-accessible background jobs" is still speculative.

### Risk assessment
MCP adoption is real and large at the ecosystem level, but **async Tasks are experimental and production usage for infra tools is nascent.** Building the whole product around MCP would be betting on a still-forming spec. Building the HTTP queue first — with an API deliberately compatible with the MCP task lifecycle — captures the upside without the risk.

**Recommendation:** ship the HTTP queue; use MCP compatibility as a differentiator in launch messaging; add the MCP task adapter as a fast-follow once SEP-1686 SDK support matures and the queue shows traction.

---

## 12. Commercial paths

### Path 1 — Bootstrapped open-core *(lower risk, proven)*
Keep the core MIT. Sell a **Pro** tier (workflows, advanced observability/retention, multi-tenancy, priority support) as a paid add-on or license key — the Sidekiq/River/Oban model.
- **Pricing anchors:** ~$99/mo entry (Sidekiq Pro), ~$269/mo enterprise (Sidekiq Enterprise)
- **Proof:** Sidekiq, solo-run, "closer to $10m than $1m in annual revenue"

### Path 2 — Managed cloud *(higher upside, higher risk)*
Hosted service exposing the HTTP API, consumption-priced (QStash's $1/100K messages or Trigger.dev's per-run + compute as anchors).
- **Where VC-backed peers play:** Trigger.dev, Hatchet, DBOS, Inngest
- **The warning:** hosted push-queue margins are thin; Quirrel and Mergent exited via acquisition, Defer shut down
- **Threshold:** if a hosted MVP can't clear ~$5–10K MRR within ~6–9 months, stay OSS/open-core

### Path 3 — Separate commercial dashboard *(the pragmatic middle)*
BullMQ → taskforce.sh; River → River Pro/riverui. Core stays free and MIT; the paid product is a distinct artifact. **Best fit for a solo maintainer.**

### Signals that should decide the path
- **Workflow requests dominating issues/discussions** → build the DAG engine and make it the first paid feature
- **Strong inbound "can I self-host this for my team?"** → paid support/dashboard tier
- **Strong hosted interest + >1,000 stars + >10 deployments in 90 days** → consider a managed beta
- **Users repeatedly hitting throughput/bloat limits** → invest in scaling (partitioning, batched dispatch) before adding features

---

## 13. Consolidated action list

### Now (weeks 0–8) — build the MVP
1. Build the HTTP queue server as a **new repo**, Docker-deployable, using pgqueuer as the engine
2. Scope exactly to the 8 MVP items (§10); adopt the Standard Webhooks signing spec
3. Design the API to be compatible with MCP async task semantics (cheap now, expensive later)
4. Document the two footguns (pgbouncer/LISTEN+NOTIFY, autovacuum/bloat) with copy-paste fixes
5. Add OpenTelemetry export
6. Adapt the dashboard: DLQ inspect/requeue, per-endpoint delivery logs
7. Write the three priority tutorials (Stripe webhooks, Next.js onboarding emails, outbox in any language)
8. Publish the honest "when NOT to use this" page
9. Ship Docker Compose + Fly.io deploy path (`fly.toml`, Dockerfile)

### Launch (weeks 8–10)
10. Show HN + r/nextjs + r/selfhosted + Supabase/Postgres communities + Lobsters
11. Brandur-style launch essay: transactional enqueue, no Redis, the cost math
12. Template live at launch

### Measure (through day 90)
13. Track stars (500–1,000+), deployment reports (10+), external contributors (3+), Docker pulls
14. Apply the kill/pivot threshold honestly

### Fast-follow (post-validation only)
15. MCP async-task adapter aligned to SEP-1686; extend the existing MCP server to enqueue/inspect
16. TypeScript SDK first, then Go, wrapping the HTTP API
17. Pull/long-poll HTTP endpoint for always-on and rate-controlled consumers
18. Basic job chaining / fan-out (the #1 paid feature everywhere else)
19. Batching and unique/singleton jobs (extend the existing dedupe keys)
20. Publish throughput benchmarks on commodity Postgres + partitioning/vacuum guidance

### Do NOT (first 90 days)
- Build a hosted cloud
- Add DAGs/workflows or multi-tenancy
- Enter the outbound-webhook-gateway category against Svix/Hookdeck
- Gate the core queue behind a paywall

---

## 14. Caveats and source-quality notes

**On competitor claims:**
- Several competitive claims ("Convoy wound down," "QStash cloud-only," "Zeplo still operating") come from vendor/SEO-marketing pages (Svix, Hookdeck, Hook0, buildmvpfast) and are directional. **The "Convoy wound down" claim is specifically disputed by Hook0**, which says Convoy still ships releases monthly. Core facts (QStash cloud-only, Convoy = webhook gateway on Elastic License) are corroborated across independent sources.
- **Zeplo's continued operation into 2026** is inferred from a live, current-looking site, not independently confirmed.
- **Svix funding** is reported as ~$13.1M total (Tracxn); an earlier "$17M" figure cited by Hook0 could not be confirmed — the two sources disagree.

**On testimonials:**
- Most named-customer quotes (Humata/Dan Rasmuson, Navattic/Ryan Downing, Zapier/Ben Biran, Streamlined/Adam Skjervold, Aomni/David Zhang, Cohere) come from **vendor marketing pages**. Names and titles are attributed, but these are curated testimonials, not independent reviews. Treat as directional evidence of *segments*, not neutral validation. Midday's Trigger.dev usage is from a first-party engineering blog (higher credibility). One QStash testimonial ("Ishan Gupta, Co-founder") does not name the company.
- Postgres-vs-Redis/Kafka sentiment quotes are **genuine unsolicited developer discussion** (HN "Choose Postgres queue technology" thread, dev.to) — the highest-authenticity material here — but HN usernames are pseudonymous.

**On numbers:**
- Trigger.dev's "30,000+ developers" and Inngest's ARR are company-reported. Hatchet's ~$500K raise is aggregator-sourced and may understate totals. Sidekiq revenue figures are Mike Perham's own statements at different dates (a consistent trajectory, not audited).
- **PyPI download counts overstate human adoption** (CI/mirrors inflate them). ~160K/mo is a directional signal of healthy but niche usage, not 160K users.
- pgqueuer's stated ~1,453 stars / ~160K monthly downloads and exact feature list were taken as given from the brief; download counts were not independently re-verified.
- **Throughput ceilings vary widely** with hardware, tuning, and access pattern. The "~2K–5K jobs/min migration" and ">10K msgs/sec" figures are specific reports, not universal limits. **Your own benchmarks should set the honest number.**

**On timing:**
- MCP async Tasks (SEP-1686) is accepted but experimental; SDK support and production usage are still maturing as of early-to-mid 2026. Any MCP feature carries spec-churn risk.
- Market facts (acquisitions, pricing, defaults like Rails 8 Solid Queue) are current as of the sources cited (2022–2026). **Re-verify pricing and status before publishing any public comparison.**
- Spooled launched Dec 2025 and is unproven — but its existence means the GAP A window is beginning to close. Move with some urgency.
