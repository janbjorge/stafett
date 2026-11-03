# Stafett roadmap

**Status:** pivoting from the hosted HTTP relay to a self-hosted worker on the
customer's own Postgres (2026-10-24). The hosted build is frozen at commit
`a576927`; read its phases, old ADRs 0001-0049, and old notes there with
`git show a576927:<path>`.

**Direction:** `product-direction.md` is the concise current vision, scope,
and validation gate. `release-plan.md` carries publishing work. This file
carries state.

---

## Session handoff

Rolling state for whoever (human or agent) picks this up next. Update this
section at the end of a working session; keep it short and factual.

**Last updated:** 2026-11-03

**Image per role (2026-11-03):** `STAFETT_ROLE` is gone. The roles are two
images, `stafett-enqueue` and `stafett-deliver`: `deploy/Dockerfile` targets
that share every layer and differ only in `CMD`. The role is the command
(`enqueue`, `deliver`, or `setup`), and anything else exits with usage. Chart
0.2.0 renames values `api`/`worker` to `enqueue`/`deliver`, and the
Deployments and Service with them. Compose services are `enqueue` and
`deliver`. ADR 0001 amended.

**Raw-body enqueue (2026-11-03):** `POST /enqueue` takes the payload as its
raw body (UTF-8, at most 1 MiB) and sends it byte for byte, with the request's
`Content-Type`. Options moved to request headers: `Stafett-Url`,
`Stafett-Delay-Seconds`, `Stafett-Dedupe-Key`, and `Stafett-Header-<name>`.
Envelope v3 holds `payload` as text. v1/v2 rows and the JSON `payload` are
gone, and there is no `content-type` default. ADRs 0003, 0004, 0005, and 0007
amended in place (pre-alpha).

**Documentation direction (2026-11-03):** added `notes/product-direction.md`
as the concise source for vision, buyer, MVP boundary, validation, and source
hierarchy. Key, usage, and billing designs remain deferred until validation.
The landing page and portal call to action now match the self-hosted MVP.

**Documentation consolidation (2026-11-03):** removed superseded model,
epic, research, hosted-era configuration, and deferred billing/key notes.
Keep internal direction in `product-direction.md`, release work in
`release-plan.md`, and durable implementation decisions in the ADRs.

**Docs navigation (2026-11-03):** the public header now has one Docs entry
point. Individual documentation links live in a desktop sidebar that collapses
to a compact mobile navigation row. Long code examples wrap instead of
requiring horizontal scrolling.

**Landing page (2026-11-03):** the hero leads with reliable webhooks where the
app runs, then shows a first delivery before the implementation details.

**Market research (2026-11-03):** The self-hosted category is crowded.
Validate adoption before choosing billing or paid features.

**Just landed (2026-10-24):**
- Pivot notes: the model, the MVP plan, and the epics.
- pgqueuer pinned to 1.6 (`worker/pyproject.toml`). The vendored half of
  `worker/migrations/0001_schema.sql` is regenerated from 1.6; the 1.3 DDL
  lacked the `slot` column and failed the Postgres tests.
- ADR reset: old ADRs 0001-0049 deleted, replaced by a focused set that carries
  only the rules that survive the pivot. `decisions/README.md` maps old
  numbers to new ones. Hosted-era notes deleted, including the data
  model, GDPR, legal drafts, product brief, and pricing model (recoverable
  at `a576927`). E1 and E7 write fresh ones where needed.

**Not done from E0:**
- `hosted-final` tag: not created. The user declined it for now; `a576927`
  is the recovery point.
- License: Apache-2.0 is the proposal in ADR 0001; `LICENSE` is unchanged
  and #14 is open.
- Issue triage: not started. Draft first, apply after approval.

**Direction fix (2026-10-24):** enqueue is HTTP, not SQL. The customer's
container serves `POST /enqueue` on their own Postgres and answers `202`
only after the commit. No auth in the MVP; opt-in auth later. Stafett ships
no SQL functions, views, or roles: replay, cancel, and monitoring are
pgqueuer's `pgq` tools. ADR 0001 and 0004 (renamed), the model, the plan,
and epics E1, E2, E4, ES, E6, E7 are rewritten to match.

**Schema install (2026-10-24):** no vendored SQL and no Stafett migration
runner. `pgq upgrade` with `PGQUEUER_SCHEMA=stafett` installs and upgrades
the data plane; the Helm chart runs it in an init container. E1's tests
are in `worker/tests/dataplane/`. Found on the way: the orjson jsonb codec
on Stafett's connections double-encodes pgqueuer's `headers` (E1 notes, fix
in E2).

**E2 started (2026-10-24):** `worker/` package, one image with two roles
(`STAFETT_ROLE=api|worker`, no default). Unit tests only; the Postgres API
tests and the end-to-end test are not written, and `worker/` is not in
pre-commit or CI yet.

**Portal schema (2026-10-24):** E4 cut pulled forward. The portal keeps
accounts, login tokens, and auth attempts; key and usage tables were removed
when those features were deferred. `TenantId` is `CustomerId` (`cus_…`).
Site copy and `docs/` were rewritten for the self-hosted worker in E7.

**Fly (2026-10-24):** `deploy/fly.toml` and the CI deploy job are gone, so a
push deploys nothing. The Fly app keeps running its last deploy until someone
stops it.

**E1 (2026-10-24):** all actions done. The codec finding is closed: the
portal's orjson `json`/`jsonb` codec is removed (no portal JSON columns),
and ADR 0007 rule 13 now forbids one. CI passed on `ded23a1`; gate ticked.

**E2 (2026-10-24):** done, gate ticked at `5566d8f`. Transaction poolers
are out of scope: `DATABASE_URL` must be a direct connection.

**E3 (2026-10-25):** key and usage work was built at `3359b53`, then removed
and deferred. `stafett-worker setup` remains; neither role needs a license
key.

**ES (2026-10-25):** `backend/` is `portal/`; data plane tests live in
`worker/tests/dataplane/`; `/about`, `/abuse`, `/terms`, `/privacy` deleted
(user's call); unused CSS and portal dependencies gone; the pure delivery
policy is `worker/.../policy.py`, checked by `tests/test_architecture.py`;
AGENTS.md is 85 lines. Numbers and gaps are in the ES status block. Open
gap: the portal's in-memory repositories stay until E5 reshapes accounts.

**Test audit (2026-10-25):** CI runs every test file in both packages
(portal 275, worker 109 on `92b5830`, none skipped; Postgres tests run in
Docker on the runner). 46 deliberate breaks of core behaviour, one at a
time: 43 caught, 1 equivalent (single-use login links are also enforced by
the store's `consumed_at IS NULL`), 2 real holes, now closed with tests:
a forged CSRF token was never tested as refused (`portal/tests/test_csrf.py`),
and cancel of a started or dead job was untested (`test_api_pg.py`). The
`stafett-worker` command now has tests (`test_cli_pg.py`). Not in CI: any
Docker image build (portal `deploy/Dockerfile`; the worker image is E6).

**License keys dropped (2026-10-25):** the worker's key gate, usage meter,
heartbeat, and report loop are removed, as are the portal's key and usage
tables. They are not MVP work. E5 is rescoped to register and onboard.
`stafett-worker setup` stays.

**E5 (2026-10-25):** done as rescoped: quickstart on the signed-in home,
consent text on the login form, `/accounts` overview and CSV for staff. The
in-memory repositories stay for now (user's call).

**E6 (2026-10-26), in progress:** `deploy/Dockerfile --target worker` builds
the worker image (non-root, entrypoint `python -m stafett_worker.main`), and
CI's `worker-image` job builds and smoke-tests it. Publishing to ghcr is
deferred (user, 2026-10-26): build only, never push.

`examples/quickstart/` runs Postgres, setup, api, worker, and a receiver
that verifies signatures; one `curl` shows a verified delivery.

`examples/kubernetes/stafett-worker.yaml` runs both roles under the
restricted Pod Security Standard; verified on k3s (details in E6).

`deploy/helm/stafett-worker/` renders the same objects; CI's `helm-chart`
job fails if the two drift.

The root `docker-compose.yml` runs the portal and the worker together.

**E7 docs (2026-11-03), in progress:** `docs/` and the README describe the
self-hosted worker, with ASCII diagrams (architecture, a job's sequence, the
status machine, the Kubernetes topology). All eight pages are public on the
site, with a docs nav. Details in the E7 status block. Found while running the
quickstart verbatim:
- A Postgres restart stops the worker's delivery loop for good, with no log
  line. `/healthz` turns `503`, so Kubernetes restarts it; Compose does not
  (no healthcheck or restart policy). The api keeps answering `202`.
- Retries can start up to 5 s late: once in Compose (one worker) the gaps
  were 1.0, 5.0, 5.0, 8.1 s against 1/2/4/8 s; on k3s (two workers) they were
  exact. pgqueuer wakes at the next deferred ETA (`qm.py`
  `_effective_dequeue_timeout`); the miss looks like a race.
- `pgq failed` shows no reason; it is in
  `pgqueuer_log.traceback->>'exception_message'`.
- Worker logs drop `extra={}` (`logging.basicConfig` default format), so the
  "delivery attempt" line carries no job id or reason.
Still hosted copy: the landing page and the privacy page.

**Focus (user, 2026-11-03):** the free self-hosted worker only. The portal
and dashboard are paused. Chart tested on a throwaway k3s v1.33.1 (restricted
PSS): install, delivery with signature check, upgrade, Postgres restart
(liveness recovers the worker in about 30 s), ResourceQuota. Fixed: `setup`
init container resources (`setup.resources`), and a nil lookup under
`helm upgrade --reuse-values`. A docs audit against the code fixed about 20
claims. Hosting plan: `notes/release-plan.md`, blocked on the license (#14)
and repository visibility (the repo is private).

Code issues found, not fixed (need the user's go-ahead):
- the worker does not exit or reconnect when its database connection drops;
- `POST /enqueue` answers 500, not 422, for integers past 64 bits and huge
  `delay_seconds`;
- `content-length`, `transfer-encoding`, `connection` pass through as
  forwarded headers; a non-ASCII header value kills the job with an
  unlisted reason;
- `ENGINE` pins only schema and channel; `PGQUEUER_PREFIX`,
  `PGQUEUER_DURABILITY`, table names, and `QUEUE_TABLE` still apply;
- the api's `/healthz` never touches the database (#10).

**Next action:** E6: the managed Postgres matrix (Supabase, Neon, RDS),
which needs accounts the user creates. The read-only site deploys to Fly after
portal CI passes; it runs `site_app` and needs no database.
Portal leftover: `STAFETT_API_BASE_URL` (`portal/src/stafett/config.py`)
only served the removed usage report.


**Open:** `notes/` holds pricing and competitive analysis. The repo is
private, so nothing to do now; decide before it is ever made public.

---

## MVP gates

Tick a delivery milestone here when its stated criteria hold, with the date
and the commit.

- [ ] E0 Decide and freeze
- [x] E1 Data plane schema (`pgq upgrade`), 2026-10-24, CI green at `ded23a1`


- [x] E2 Worker: enqueue API and delivery, 2026-10-24, CI green at `5566d8f`
- [~] E3 Worker license key and usage reporting: built at `3359b53`, removed 2026-10-25 (deferred, major TODO)
- [x] E4 Cut the hosted job relay and billing, 2026-10-24 (ticked 2026-10-25; CI green on later commits, last at `3359b53`)
- [x] ES Major simplification, 2026-10-25, hooks green at `4914cc1`; gaps in the ES status block
- [x] E5 Portal: register and onboard (rescoped), 2026-10-25, hooks green at `4871dcc`
- [ ] E6 Packaging
- [ ] E7 Docs and site
- [ ] E8 Launch

## Validation

The go/kill numbers are in `product-direction.md`. Record measured values
here after launch.
