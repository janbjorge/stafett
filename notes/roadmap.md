# Stafett roadmap

**Status:** Phase 1 in progress — in-memory slice works, Postgres pending. Aug 2026.
**Infra:** local Docker Compose; reference / demo deploy on **Fly.io**.
**Source of truth for scope:** `stafett-product-brief.md` §6–§9.

---

## Session handoff

Rolling state for whoever (human or agent) picks this up next. Update this
section at the end of a working session; keep it short and factual.

**Last updated:** 2026-08-03

**Next action:** decide pgqueuer integration **A** vs **B** (see blocker below),
then build the Postgres/pgqueuer adapter to close Phase 1.

**Open blocker — pgqueuer integration A vs B.** Gates the Postgres adapter, which
gates all of Phase 2 (retries, DLQ, signing). Recommendation is **A: pgqueuer owns
the loop**, entering as an input adapter that calls `DeliveryService.deliver`, so
retries/backoff/cron/dedupe come from the engine rather than being rebuilt. The
hexagonal reshape (ADR 0007) already put the worker outside the core, so A is a
clean fit. Record the outcome as an ADR.

**Done and proven:** in-memory `enqueue → deliver → status` slice, hexagonal
layout with the import-guard test, `NewType` ids, 100% line coverage on what
exists. `uv run pytest`, `ruff check`, and `mypy` are all green.

**Environment caveat:** the Docker daemon has been down locally, so
`docker compose up` and any Postgres-backed integration test are written-but-
unverified. Start the daemon before trusting Phase 0's container exit criteria.

**Repo:** `main` tracks `origin/main`. `.DS_Store` is gitignored and untracked.

---

## Current state

- Product thesis, cut-list, and competitive map: done
- Repo layout + empty modules: done
- Docs stubs (anti-personas, footguns): skeleton
- Phase 0 foundations: mostly done (see below)
- Name: pending spelling test (parallel, not blocking)

## Architecture decisions (see notes/decisions/)

- **0003** — API/domain never import pgqueuer; access via a `QueueBackend` port
  (`PgQueuerBackend` prod, `InMemoryBackend` tests/demo).
- **0004** — Tiers: free = one shared Postgres (soft tenancy, `tenant_id` on every
  job); paid = dedicated Postgres + Stafett per customer. Build slice
  single-tenant first but put `tenant_id` on jobs from the start.
- **0005** — `InMemoryBackend` is tests/demo only, not the free tier.
- **0006** — Queries/Services: thin endpoints → services (unit of work) →
  queries on a `Connection`. Pydantic only at the API edge; dataclasses inside.
- **0007** — Hexagonal: `domain/` (pure) vs `adapters/` (fastapi/httpx/pgqueuer).
  Import-guard test keeps the core clean. pgqueuer worker = input adapter.
- **0008** — Domain ids are `NewType` (`JobId`, `TenantId`); mypy blocks mixing
  a raw `str`/`uuid` or swapping the two. Generate via `new_job_id()`.

## Phase 0 defaults (locked)

No custom CLI · API via **gunicorn** + uvicorn workers · delivery via **`pgq run`** ·
UUID job ids · htmx dashboard later · uv for deps · **Python 3.14** · Postgres 17 (local).

**Perf stance (light):** IO-bound delivery on asyncio + uvloop; single pooled
`httpx.AsyncClient`; no event-loop blocking; free-threaded build only if a
CPU hotspot is measured. Add a rough jobs/sec benchmark in Phase 5.

---

## Phase 0 — Foundations (days 1–3)

- [x] `pyproject.toml` + `uv.lock` — managed with **uv** (`uv sync`, `uv run`); no custom CLI
- [x] Config: DB URL, signing secret, **direct listener DSN** (non-pooled)
- [x] FastAPI app + `GET /health`
- [x] Process entrypoints: gunicorn (API) + `pgq` (worker later) — no `stf`
- [x] Docker Compose: Postgres + API (config validates; build/up needs Docker daemon)
- [x] Dockerfile (multi-stage, `uv sync`)
- [x] Smoke test green (`uv run pytest`)
- [ ] Schema via pgqueuer + Stafett delivery/DLQ tables — moved to Phase 1 (needs backend port)
- [ ] Spelling test in parallel (3 English-speaking devs)
- [ ] Verify `docker compose up` end-to-end once Docker daemon is running

**Exit:** `docker compose up` → `/health` responds; `uv run pytest` passes.
Code exit met; container run pending a live Docker daemon.

---

## Phase 1 — Vertical slice (week 1)

- [x] Job models shaped for MCP call-now / fetch-later (`job_id` + status URL)
- [x] `POST /enqueue`
- [x] `GET /jobs/{id}`
- [x] Push worker: dequeue → HTTPS POST → ack on 2xx (in-memory adapter)
- [x] Tests: enqueue + successful delivery
- [ ] Pgqueuer adapter + Postgres integration test

**Exit:** enqueue → callback hit → status = delivered is proven in-memory.
Postgres integration remains before Phase 2.

---

## Phase 1.5 — Architecture reshape (before Phase 2)

Behavior-preserving move to hexagonal (ADR 0007) + services (ADR 0006). No new
features mixed in.

- [x] `domain/jobs/` (frozen-dataclass models, errors, ports/input+output, service)
- [x] `adapters/{api,queue,http}` — move existing api/queue/delivery under adapters
- [x] Extract `JobService`; endpoints call the service, not `QueueBackend`
- [x] `CallbackClientPort` + httpx adapter for delivery
- [x] Import-guard test: `domain` must not import adapters/pgqueuer/httpx/fastapi
- [ ] Decide pgqueuer integration **A** (engine owns loop; recommended) vs **B**

**Exit:** 7 tests green after the move; guard test passes.

---

## Phase 2 — Delivery reliability (weeks 2–3)

The product. Every path needs a test.

- [ ] Retries + exponential backoff
- [ ] Max attempts → DLQ
- [ ] HMAC via **Standard Webhooks** (no custom scheme)
- [ ] Signature verification golden tests
- [ ] DLQ replay (admin API first)
- [ ] Delivery attempt log (status, latency, truncated response)

**Exit:** fail → retry → DLQ → replay; signing verifies.

---

## Phase 3 — Scheduling + ops (week 4)

- [ ] Delayed delivery (`execute_after`)
- [ ] Cron → HTTP
- [ ] Priority + dedupe key
- [ ] OpenTelemetry / Prometheus export
- [ ] Footgun docs: pgbouncer listener + concrete autovacuum settings

**Exit:** cron fires callback; delayed job waits; metrics scrapeable.

---

## Phase 4 — Dashboard + Fly deploy (weeks 5–6)

- [ ] Dashboard: backlog, DLQ inspect/replay, per-endpoint delivery logs
  - Open: adapt pgqueuer FastAPI+htmx vs separate SPA (lean adapt-first)
- [ ] Real `deploy/Dockerfile`
- [ ] `deploy/fly.toml` filled out; `fly launch` / `fly deploy` documented
- [ ] Fly Postgres (or attach existing): **listener uses direct DSN**, not pooled proxy
- [ ] MIT LICENSE, README with SEO one-liner

**Exit:** stranger can Compose locally *or* `fly launch` a working demo.

---

## Phase 5 — Launch readiness (weeks 7–8)

- [ ] Examples: Stripe webhooks, Next.js onboarding email, outbox any-language
- [ ] Docs hardened (idempotency / at-least-once everywhere)
- [ ] Rough throughput smoke benchmark
- [ ] Launch essay + Show HN title
- [ ] Fly demo app live for HN readers

**Exit:** cold-clone tutorials work; Fly path works; kill metrics defined.

---

## Phase 6 — Launch + 90-day gate

Channels: Show HN, r/nextjs, r/selfhosted, Supabase/Neon, Lobsters.

| Metric | Target |
|---|---|
| Stars | 500–1,000+ |
| Reported deployments | 10+ |
| External contributors | 3+ |
| Docker pulls | thousands |

**Miss:** fold HTTP layer into pgqueuer; do not build cloud.
**Hit:** unlock fast-follows below.

---

## Fast-follows (post-validation only)

1. MCP async task adapter (SEP-1686) — API already shaped for it
2. Extend MCP server for enqueue/inspect
3. TypeScript SDK, then Go
4. Pull / long-poll endpoint
5. Basic chaining / fan-out *if* issues demand it
6. Benchmarks + partitioning if users hit limits

Monetization deferred. Best solo fit later: separate commercial dashboard. Never gate the core queue.

---

## Infra notes (Fly.io)

- **Local** = Compose. **Reference deploy / public demo** = Fly.
- App (gunicorn) and worker (`pgq run`) may share a Machine or run as two;
  prefer one Machine until scale forces a split.
- Postgres: Fly Postgres is fine for demos; production users bring their own. Document both.
- `LISTEN/NOTIFY` breaks under transaction pooling — set `LISTENER_DATABASE_URL` to a direct session. Call this out in Fly docs; it's the #1 footgun for serverless/pooled Postgres.
- Secrets via `fly secrets` (signing key, DB URLs). Never log them.
- Railway/Render marketplace templates are **out** for now; revisit only if Fly friction shows up at launch.

---

## Frozen non-goals

Multi-tenant fairness · DAGs/workflows · inbound webhook gateway · hosted SaaS · SSO/RBAC · Kafka/SQS ingestion.
