# Stafett master plan and tracker

**Goal** (from `product-direction.md`): publish the free self-hosted worker,
then learn within 90 days whether people adopt it. Go: at least 10 reported
deployments, issues from strangers, and 500 stars. Kill: fold
`stafett.deliver` into pgqueuer.

This file is the entry point. It says where the work stands, what is next,
who owns it, and what waits for a decision. It does not repeat the other
documents:

- `product-direction.md`: product, buyer, MVP boundary, validation gate.
- `release-plan.md`: how the image and chart are built and published.
- `decisions/`: ADRs, the binding architecture rules.
- `AGENTS.md` (repo root): invariants and style for every change.

Statuses: `todo`, `doing`, `done`, `dropped: why`, and `blocked: why` for
a block from outside this file. "Needs" lists task ids, decisions (`D3`,
or one item of a decision, `D6-B`), and whole phases (`phase 1`). A `todo`
task is ready when every need is met: a task done or dropped, a decision
named in the "Decided" table, a phase whose tasks are all done or dropped.
`uv run notes/progress.py` shows what is ready and what waits on what.
`--check` fails on an unknown need, a task without a "Done when" check, a
Sonnet task without "Files", and two `doing` tasks that share a file;
pre-commit runs it when this file changes.

## 1. Session handoff (rewrite at the end of every session)

- **Updated:** 2026-12-06.
- **Stage:** phases 0 to 3, 5, and 8 are done. `v0.4.0` is tagged on
  `7815202` and its release is published (2026-12-06); image
  `ghcr.io/janbjorge/stafett:0.4.0` and chart `charts/stafett` 0.4.0 pull
  without a login. The repository is public, and https://stafett.dev serves
  from Pages and installs 0.4.0.
- **Next action:** jb, for the launch: the rest of T6.5 (private
  vulnerability reporting, the draft releases `v0.1.0` to `v0.3.0` deleted),
  then the Show HN post.
- **For jb, outside the repo:** stafett.dev serves from Pages, so stop
  the Fly app `stafett` and remove the repository secret
  `FLY_API_TOKEN`. The ignored file
  `portal/.logfire/logfire_credentials.json` holds a Logfire credential:
  revoke it or keep it, then delete `portal/` (only ignored local files
  are left there).
- **Review follow-up (2026-12-06):** done and pushed: the default
  retry budget is 20 attempts (about 58 minutes), docs say forwarded tokens
  show on the dashboard and payloads are UTF-8 only, release.yml runs CI
  before it publishes (first exercised on the next tag), and the site
  self-hosts Inter and has Open Graph tags, robots.txt, sitemap.xml, and
  `/docs/`. Kept as decided: no auth (reference "Why no auth"), `host` is
  the caller's (ADR 0005), light theme by default. Not built, no decision
  yet: a Helm hook Job for `setup` so the runtime role needs no DDL, and a
  liveness check for `deliver` (it has no HTTP server; it exits when it
  loses Postgres).
- **In progress:** none.
- **Not committed:** none.
- **Earlier handoff text:** `git show 0df3aad:notes/roadmap.md`. The
  hosted build is frozen at `a576927`.

## 2. Decisions

Open, waiting for jb: none. The reasoning behind D1 to D8 is in
`git show d22fd16:notes/roadmap.md`.

Decided:

| Date | Decision |
|---|---|
| 2026-10-24 | Self-hosted on the customer's Postgres; enqueue is HTTP, not SQL (ADR 0001, 0004) |
| 2026-10-24 | Transaction poolers are out of scope; `DATABASE_URL` is a direct connection |
| 2026-10-25 | License keys and usage reporting are not MVP work |
| 2026-10-26 | Build the images, never push, until jb approves |
| 2026-11-03 | Focus is the free self-hosted worker; the portal and dashboard are paused |
| 2026-11-03 | One image per role: `stafett-enqueue`, `stafett-deliver` (ADR 0001) |
| 2026-12-03 | D6-A, D6-H: the portal dies, the stafett.dev site included. Its code is at `0df3aad` (jb) |
| 2026-12-03 | D1: Apache-2.0, published as a new public repository from one fresh commit; this repository stays private as the archive (jb) |
| 2026-12-03 | D2: deployments are counted from a pinned GitHub Discussion plus ghcr pull counts, read weekly (jb) |
| 2026-12-03 | D3: upgrade pgqueuer to 2.2.x after the cuts (T2.4, T2.5) (jb) |
| 2026-12-03 | D3 amended: depend on pgqueuer's main branch (git, pinned in `uv.lock`), not 2.2.x; v0.1.0 needs a released pgqueuer (T3.9) (jb) |
| 2026-12-03 | D4: no managed Postgres blocks launch; test one jb already has access to, if any; the docs list the rest as untested (jb) |
| 2026-12-03 | D5: delete every branch but `main`; done in T0.2 (jb) |
| 2026-12-03 | D6: the cut list B to V is accepted in full (rows tagged D6-B to D6-V); optional signing and the dedupe key stay (jb) |
| 2026-12-03 | D7: beyond the core, only in-transaction enqueue as a documented pgqueuer recipe for Python (T5.8); `pgq web` and token auth stay parked (jb) |
| 2026-12-03 | D8: the gate stays as `product-direction.md` has it: 10 reported deployments, issues from strangers, 500 stars (jb) |
| 2026-12-04 | D3 closed: pgqueuer 2.3.0 is released (tag `v2.3.0` is `dee4f0e`); Stafett depends on it from PyPI (T3.9) (jb) |
| 2026-12-04 | T3.7: `release.yml` accepted as drafted: `ghcr.io/janbjorge/stafett` and `oci://ghcr.io/janbjorge/charts`; every `v*` tag moves `latest`; image and chart publish before jb publishes the draft release; no CI gate, so tag only a commit with green CI (jb) |
| 2026-12-04 | Actions are pinned to full commit SHAs with the version in a comment (T3.10) (jb) |
| 2026-12-04 | D1 amended: no new repository for now. The MVP ships from this repository, history included; it goes public before the announcement (T6.5) (jb) |
| 2026-12-04 | The packages stay private until launch, since a public package cannot go private again. T6.2 runs against them logged in to ghcr; T6.5 makes the packages, the release, and the repository public together (jb) |
| 2026-12-04 | A published version never changes: fixes ship as a new version, never a re-cut tag. The T5.6 docs ship as 0.2.0 (jb) |
| 2026-12-04 | stafett.dev becomes one static page in the original portal theme, served by GitHub Pages; the Fly app stops (T6.8, T6.9) (jb) |
| 2026-12-04 | The site also serves the docs, rendered from `docs/*.md` at build time, so readers never need GitHub to learn Stafett; links to GitHub may stay (T6.10) (jb) |
| 2026-12-04 | D7 amended: no pgqueuer recipe. Stafett is the abstraction over pgqueuer; the docs show no code that needs pgqueuer and point to pgqueuer's docs instead (T6.11). The site defaults to light, and a chosen theme sticks (T6.12) (jb) |
| 2026-12-04 | Lean on Stafett's own surface; add to it when needed. The `enqueue` app mounts pgqueuer's dashboard router at `/dashboard` and its metrics router at `/metrics`, without auth for now; the docs stop teaching `pgq`. Cancel arrives with the dashboard (T6.14, T6.15) (jb) |
| 2026-12-04 | No management container: `setup`, already the init container, also applies pgqueuer's autovacuum settings; log pruning stays SQL in the docs (T6.16) (jb) |
| 2026-12-04 | Launch deferred: T6.5 (and with it T6.4, T6.6, T6.9) and jb's look at the T6.13 charts wait for jb's go. The 0.3.0 image and chart stay private (jb) |
| 2026-12-04 | D4 amended: Stafett never sets up or tests a Postgres instance for its users; they run their own. The docs ask only for a direct connection. T4.1 dropped (jb) |
| 2026-12-05 | Helm and Compose must be a dream to work with: phase 8. The chart is renamed `stafett` before launch (jb) |
| 2026-12-06 | Authentication is out of scope for now. The docs say why in `docs/reference.md`, "Why no auth", and point to a reverse proxy such as Caddy and to Kubernetes-native tools; they give no proxy recipe (jb) |

## 3. Tasks

A task starts when it is ready (see the top of this file), so "Needs"
sets the order. A gate is the check that closes its phase. Old epic
labels: E0 is phase 0, E6 is phases 3 and 4, E7 is phase 5, E8 is phases 6
and 7.

Findings come from the 2026-12-03 audit. "Checked" means re-checked by
hand or by a test run; the rest are from reading code.

### Phase 0: decide and clean up

| ID | Task | Needs | Done when | Status | Owner | Files |
|---|---|---|---|---|---|---|
| T0.1 | `LICENSE` and ADR 0001 rule 9 follow D1; close #14 | D1 | `LICENSE` matches D1; ADR amendment appended | done | jb, main session | `LICENSE`, ADR 0001 |
| T0.2 | Delete the old branches | D5 | `git branch -a` shows only `main` | done | main session | |

**Gate:** D1 to D6 answered.

### Phase 1: cut to the core (D6)

Each row is one commit for one Sonnet worker. It removes the code and its
tests, updates `docs/`, and appends an ADR amendment where a rule changes.
Rows that share a file are chained through "Needs". When jb vetoes a D6
item, every row tagged with it is dropped, and the next row in the chain
goes on.

| ID | Task | Needs | Done when | Status | Owner | Files |
|---|---|---|---|---|---|---|
| T1.1 | Delete the portal and the site (D6-A): `portal/`, `deploy/fly.toml`, the root `docker-compose.yml`, the portal stages of `deploy/Dockerfile`, the portal and Fly jobs in CI, the portal pre-commit hooks. Docs link to each other with relative links and install the chart from a checkout. ADR 0007 amended, ADR 0008 superseded | D6-A | Both images build; CI and pre-commit YAML parse; `helm lint --strict` passes; `rg -i 'portal\|fly' .github deploy docs` finds nothing | done: ea87399 | main session | |
| T1.2 | Delete the plain manifest and its drift check (D6-G): `examples/kubernetes/stafett-worker.yaml`, `deploy/helm/check_manifest.py`, the CI step "Chart defaults match the plain manifest", its `.dockerignore` line, the "Plain Kubernetes manifest" section of `docs/deployment.md` | D6-G | `rg -l 'check_manifest\|kubernetes/stafett-worker' .github deploy docs examples .dockerignore` finds nothing | done: 1e3f952 | Sonnet | `examples/kubernetes/stafett-worker.yaml`, `deploy/helm/check_manifest.py`, `.github/workflows/ci.yml`, `.dockerignore`, `docs/deployment.md` |
| T1.3 | Delete `GET /jobs/{id}` and `DELETE /jobs/{id}` (D6-B): the routes and `JobStatusResponse` in `api.py`, the status and cancel SQL (`jobs.py:111-205`), their tests. Getting-started step 3 checks the receiver's log instead. ADR 0004 amended | D6-B | `rg '/jobs\|JobStatusResponse\|cancel_job' worker docs` finds nothing; `uv run pytest tests/test_api_pg.py tests/test_end_to_end_pg.py -q` passes | done: 837a643 | Sonnet | `src/api.py`, `src/jobs.py`, `src/main.py`, `tests/conftest.py`, `tests/test_api_pg.py`, `tests/test_end_to_end_pg.py`, `docs/api-reference.md`, `docs/getting-started.md`, `docs/how-it-works.md`, `docs/operations.md`, ADR 0004 |
| T1.4 | Delete `Stafett-Delay-Seconds` (D6-C): the header in `api.py`, its use in `jobs.py`, the tests, the docs. ADR 0004 and ADR 0006 amended | D6-C, T1.3 | `rg -i 'delay-seconds' worker docs` finds nothing; `test_api_pg.py` and `test_end_to_end_pg.py` pass | done: f07e6f2 | Sonnet | `src/api.py`, `src/jobs.py`, `tests/test_api_pg.py`, `tests/test_end_to_end_pg.py`, `docs/api-reference.md`, `docs/configuration.md`, ADR 0004, ADR 0006 |
| T1.5 | Delete the auth placeholder `current_caller` and `Caller` (`api.py:43-57`) (D6-F) | D6-F, T1.4 | `rg 'current_caller\|class Caller' worker` finds nothing; `test_api_pg.py` passes | done: 7f47081 | Sonnet | `src/api.py` |
| T1.6 | Delete `STAFETT_BLOCK_PRIVATE_URLS` (D6-D): `url_safety.py`, its call in `delivery.py:42`, the setting, its wiring in `main.py`, the tests. Docs point to an egress NetworkPolicy. ADR 0001 and ADR 0004 amended | D6-D | `rg -i 'private_urls\|url_safety\|assert_public_url' worker docs deploy` finds nothing; `test_delivery.py` passes | done: 6b77214 | Sonnet | `src/url_safety.py`, `src/delivery.py`, `src/settings.py`, `src/main.py`, `tests/test_delivery.py`, `docs/configuration.md`, `docs/troubleshooting.md`, ADR 0001, ADR 0004 |
| T1.7 | Delete `STAFETT_RETRY_INITIAL_DELAY_SECONDS`, `STAFETT_RETRY_BACKOFF_MULTIPLIER`, `STAFETT_HOST`, and the delay-order check (`settings.py:94`). `main.py` keeps today's defaults (1 s, 2.0, `0.0.0.0`) as constants (D6-K) | D6-K, T1.6 | `rg -i 'INITIAL_DELAY\|BACKOFF_MULTIPLIER\|STAFETT_HOST' worker docs deploy examples` finds nothing; `test_end_to_end_pg.py` passes | done: d309af2 | Sonnet | `src/settings.py`, `src/main.py`, `tests/test_end_to_end_pg.py`, `docs/configuration.md` |
| T1.8 | Delete `STAFETT_PORT`, `STAFETT_DELIVERY_CONNECT_TIMEOUT_SECONDS`, `STAFETT_RETRY_MAX_DELAY_SECONDS`. `main.py` keeps 8000, 5 s, and 300 s as constants (D6-P) | D6-P, T1.7, T1.2 | `rg 'STAFETT_PORT\|STAFETT_DELIVERY_CONNECT_TIMEOUT_SECONDS\|STAFETT_RETRY_MAX_DELAY_SECONDS\|delivery_connect_timeout_seconds\|retry_max_delay_seconds\|settings\.port' worker docs deploy examples .github` finds nothing; `test_end_to_end_pg.py` passes | done: 3e33bea | Sonnet | `src/settings.py`, `src/main.py`, `tests/test_end_to_end_pg.py`, `docs/configuration.md`, `values.yaml`, `templates/_helpers.tpl`, `.github/workflows/ci.yml` |
| T1.9 | Deliver runs without an HTTP server and exits non-zero when its delivery loop ends (D6-E). `deliver` becomes `asyncio.run` of the consumer, with no FastAPI or uvicorn; today its one connection (`main.py:71`) dies with Postgres and the process stays up. `api.py` loses `serve_jobs` and the consumer check in `/healthz`. CI's smoke step checks that deliver keeps running instead of calling `/healthz` | D6-E, T1.5, T1.8 | A Postgres test ends the worker's backend with `pg_terminate_backend` and the deliver coroutine raises; `test_end_to_end_pg.py` passes | done: 6adaaa5 | Sonnet | `src/main.py`, `src/api.py`, `tests/test_deliver_pg.py` (new), `tests/conftest.py`, `.github/workflows/ci.yml` |
| T1.10 | Delete the chart's inline-secret mode (D6-I): `templates/secret.yaml`, the checksum annotations, `secret.databaseUrl`, `secret.signingSecret`. `values.schema.json` requires `secret.existingSecret` | D6-I, T1.8 | `rg -i 'databaseUrl\|signingSecret\|checksum' deploy/helm` finds nothing; `helm lint --strict deploy/helm/stafett-worker --set secret.existingSecret=x` passes | done: 358a836 | Sonnet | `templates/secret.yaml`, `templates/_helpers.tpl`, `templates/deployment-enqueue.yaml`, `templates/deployment-deliver.yaml`, `values.yaml`, `values.schema.json`, chart `README.md`, `docs/deployment.md` |
| T1.11 | Delete `enqueue.service.type` and `enqueue.service.port`; the Service is ClusterIP on 8000 (D6-R) | D6-R, T1.10 | `rg -n 'service:' deploy/helm/stafett-worker/values.yaml` finds nothing; `helm lint --strict` passes | done: d5ade14 | Sonnet | `templates/service.yaml`, `templates/NOTES.txt`, `values.yaml`, `values.schema.json` |
| T1.12 | The chart's deliver Deployment loses its port and probes; the quickstart's deliver service gets `restart: unless-stopped`; docs stop mentioning deliver's `/healthz` (D6-E) | T1.9, T1.11 | `rg 'Probe\|containerPort' deploy/helm/stafett-worker/templates/deployment-deliver.yaml` finds nothing; `helm lint --strict` passes | done: 543c64e | Sonnet | `templates/deployment-deliver.yaml`, `templates/_helpers.tpl`, `examples/quickstart/docker-compose.yml`, `docs/deployment.md`, `docs/how-it-works.md`, `docs/operations.md`, `docs/troubleshooting.md` |
| T1.13 | One image (D6-O), part 1: `deploy/Dockerfile` has one final target and no role `CMD`; CI builds one image and runs `setup`, `enqueue`, and `deliver` from it; the quickstart builds once and sets `command:`; the `Role` docstring (`settings.py:12`) | D6-O, T1.12 | `rg -e '--target\|AS (enqueue\|deliver)' deploy .github examples` finds nothing; CI's image job is green | done: 95f77da | Sonnet | `deploy/Dockerfile`, `.github/workflows/ci.yml`, `examples/quickstart/docker-compose.yml`, `src/settings.py` |
| T1.14 | One image (D6-O), part 2: the chart runs `image.repository` with `args` `enqueue`, `deliver`, and `setup` (the init container); chart version bumped | T1.13 | `helm template x deploy/helm/stafett-worker --set secret.existingSecret=x \| rg 'image: .*stafett-(enqueue\|deliver)'` finds nothing | done: 4914a5d | Sonnet | `templates/_helpers.tpl`, `templates/deployment-enqueue.yaml`, `templates/deployment-deliver.yaml`, `values.yaml`, `Chart.yaml`, chart `README.md` |
| T1.15 | One image (D6-O), part 3: README, docs, AGENTS.md (lines 24 and 60), and an ADR 0001 amendment | T1.14 | `rg 'stafett-enqueue\|stafett-deliver' README.md AGENTS.md docs deploy examples .github` finds nothing | done: df3a991 | Sonnet | `README.md`, `AGENTS.md`, `docs/*.md`, ADR 0001 |
| T1.16 | `uvicorn` without the `standard` extras (D6-J). The re-lock needs the network | D6-J | `rg '^name = "(watchfiles\|websockets\|httptools\|pyyaml)"' worker/uv.lock` finds nothing (pgqueuer still needs uvloop, pydantic-settings python-dotenv); `test_end_to_end_pg.py` passes | done: ed05e55 | Sonnet | `worker/pyproject.toml`, `worker/uv.lock` |
| T1.17 | Drop `orjson` (D6-Q): `envelope.py:62` uses `pydantic_core.from_json`, tests use `json`. AGENTS.md style line and ADR 0007 rule 13 amended | D6-Q, T1.16 | `rg -l orjson worker AGENTS.md` finds nothing; `test_envelope.py` and `test_api_pg.py` pass | done: 472f8e4 | Sonnet | `worker/pyproject.toml`, `worker/uv.lock`, `src/envelope.py`, `tests/test_envelope.py`, `tests/test_api_pg.py`, `tests/test_end_to_end_pg.py`, `tests/dataplane/test_pgq_tools_pg.py`, `AGENTS.md`, ADR 0007 |
| T1.18 | Delete pre-launch history text (D6-L): the chart 0.1.x upgrade note (`docs/deployment.md:201`) and the envelope v1/v2 text (`envelope.py:8`) | D6-L, T1.17 | `rg '0\.1\.x\|versions 1 and 2' docs worker` finds nothing | done: 62d886a | Sonnet | `docs/deployment.md`, `src/envelope.py` |
| T1.19 | Delete the old-ADR number table in `notes/decisions/README.md` and `notes/README.md` (D6-M) | D6-M | `rg -c '^\| old ' notes` finds nothing; `test ! -e notes/README.md` | done: e1263e7 | Sonnet | `notes/decisions/README.md`, `notes/README.md` |
| T1.20 | Supersede ADR 0006 (D6-N): its status line, its index row, and the AGENTS.md SQL line it backs | D6-N, T1.3, T1.4, T1.19 | `rg 'ADR 0006' AGENTS.md` finds nothing | done: 117a5e6 | main session | ADR 0006, `notes/decisions/README.md`, `AGENTS.md` |
| T1.21 | Shrink `notes/release-plan.md` to coordinates, tags, and the chart-version rule; delete ADR 0008's file and its index row (D6-U) | D6-U, D6-T, T1.20 | `rg 'cosign\|Blocking decisions' notes/release-plan.md` and `rg 0008 notes/decisions/README.md` find nothing | done: 517ba98 | Sonnet | `notes/release-plan.md`, ADR 0008, `notes/decisions/README.md` |
| T1.22 | `.gitignore` keeps only what this repository produces (D6-V) | D6-V | `rg 'Django\|Celery\|Spyder' .gitignore` finds nothing | done: 30302d4 | Sonnet | `.gitignore` |

**Gate:** CI green. Line counts per area before and after, from `wc -l`,
in section 9.

### Phase 2: fix the core

The main session writes each failing test first (section 5), so a
Sonnet worker gets an exact target.

| ID | Task | Needs | Done when | Status | Owner | Files |
|---|---|---|---|---|---|---|
| T2.1 | **High.** Delivery logs every destination URL: httpx2 logs each request at INFO (`httpx2/_client.py:1927`), and `main()` sets the root logger to INFO (`main.py:125` today; checked). Breaks AGENTS.md "never log destination URLs". Set the `httpx2` logger to WARNING | phase 1 | A test runs one delivery with logging at INFO; no log line holds the URL | done: de534c4 | Sonnet | `src/main.py`, `tests/test_logging.py` (new) |
| T2.2 | Log lines keep their `extra={}` fields (job id, reason), which the default format drops | T2.1 | A test: one delivery's log line has the job id | done: c014cd8 | Sonnet | `src/main.py`, `tests/test_logging.py` |
| T2.3 | A `DATABASE_URL` that fails to parse prints its password in the error (`settings.py:28,36`; checked with a fake value). Likely fix: `hide_input_in_errors=True` on both settings classes | phase 1 | A test: bad URL, no password in the error | done: 79272aa | Sonnet | `src/settings.py`, `tests/test_settings.py` (new) |
| T2.4 | Switch to pgqueuer's main branch in a worktree (D3, amended: bleeding edge), then list each breaking change that touches Stafett, with file and line, from the old and new installed source and the failing tests. Confirm that the connection-failure fixes (#1120, #1169) and `shutdown_on_listener_failure` are there. No fixes | D3, phase 1 | The brief lists each change, or says there is none | done: 3 breaks, all small (pgqueuer main dee4f0e, 2.3.0) | Sonnet | `worker/pyproject.toml`, `worker/uv.lock` |
| T2.5 | Fix what T2.4 found, so Stafett runs on pgqueuer's main branch (git, pinned in `uv.lock`) | T2.4 | `uv run pytest tests/dataplane tests/test_end_to_end_pg.py tests/test_cli_pg.py tests/test_deliver_pg.py -q` passes on the pinned pgqueuer commit | done: a9551c3 | Sonnet | `worker/pyproject.toml`, `worker/uv.lock`, `src/jobs.py`, `tests/dataplane/conftest.py`, `tests/dataplane/test_pgqueuer_coexistence_pg.py` |
| T2.6 | Deliver also exits non-zero when its LISTEN health check fails: pass pgqueuer's `shutdown_on_listener_failure=True`. Fix the stale `max_concurrent_tasks` comment in `main.py` (pgqueuer main allows a cap equal to the batch) | T2.5, T1.9 | A Postgres test breaks the listener; the deliver coroutine ends with an error | done: b91e35e | Sonnet | `src/main.py`, `tests/test_deliver_pg.py` |
| T2.7 | `ENGINE` (`jobs.py:33`) pins every name and the durability. Today pgqueuer reads them from `PGQUEUER_*` (pgqueuer `domain/settings.py:185,226`): `PGQUEUER_DURABILITY=volatile` makes `setup` install UNLOGGED tables that lose jobs on a crash | T2.5 | A test sets both variables; tables stay logged and named as `schema.py:16` expects | done: b7e330a | Sonnet | `src/jobs.py`, `tests/test_cli_pg.py` |
| T2.8 | Delivery does not read the receiver's response body; only the status counts. Today the whole body is read into memory (`delivery.py:55`; `httpx2/_client.py:1830`) | phase 1 | A test with `httpx2.MockTransport`: a large response body is never read | done: a69e6be | Sonnet | `src/delivery.py`, `tests/test_delivery.py` |
| T2.9 | An attempt has one total deadline, `STAFETT_DELIVERY_TIMEOUT_SECONDS`. Today the 30 s timeout applies per read, so a slow receiver can hold a slot for a long time | T2.8 | A test: a receiver answers slowly; the attempt fails as retryable at the deadline | done: 4b9466c | Sonnet | `src/delivery.py`, `src/main.py`, `tests/test_delivery.py` |
| T2.10 | The enqueue role's `/healthz` fails when Postgres is unreachable (`api.py:290` never touches the pool): `SELECT 1` with a short timeout | phase 1 | A Postgres test: database down, `/healthz` not 200 | done: 79df3d6 | Sonnet | `src/api.py`, `tests/test_api_pg.py` |
| T2.11 | The chart allows only `ClusterIP` for the enqueue Service. `values.schema.json:67` allows `LoadBalancer` for an API with no auth (checked). Drop it if T1.11 is done | phase 1 | `helm template --set enqueue.service.type=LoadBalancer` fails | dropped: T1.11 removed the knob | Sonnet | `values.schema.json` |
| T2.12 | The image builds with pgqueuer from git: `deploy/Dockerfile`'s build stage installs `git` (the final stage does not). T2.5 broke the build: `uv sync --locked` failed with "Git executable not found". T3.9 removes `git` again | T2.5 | `docker build -f deploy/Dockerfile -t stafett-check .` succeeds and `docker run --rm --entrypoint git stafett-check --version` fails | done: f98600d | Sonnet | `deploy/Dockerfile` |

Low findings, not tasks yet: a numeric `image.tag` renders as a float
(`values.schema.json:20`); runtime pods hold DDL rights, against ADR 0004
section 10; the 60 s grace period comment assumes a whole attempt fits in
30 s (`values.yaml:45`; T2.9 makes that true); enqueue has no preStop
drain. The CI warnings on `be0c613` became T3.10.

**Gate:** each fix has a test that fails without it and passes with it.
The quickstart survives a Postgres restart with no manual step.

### Phase 3: release pipeline (`release-plan.md`)

| ID | Task | Needs | Done when | Status | Owner | Files |
|---|---|---|---|---|---|---|
| T3.1 | CI job: install the chart on kind under the `restricted` Pod Security Standard; enqueue, verified delivery, upgrade with `--reset-then-reuse-values`, uninstall. Parked if D6-T holds | phase 2 | The CI job is green | dropped: parked until a go (D6-T) | Sonnet | `.github/workflows/ci.yml` |
| T3.2 | `Chart.yaml` `version` and `appVersion` become 0.1.0, not 0.3.1 and `edge` (nothing was published); `CHANGELOG.md` with a 0.1.0 section | phase 1 | `rg edge deploy/helm/stafett-worker/Chart.yaml` finds nothing; `test -s CHANGELOG.md`; `values.schema.json` no longer says "both images" (a T1.14 miss) | done: 2d505c2 | Sonnet | `Chart.yaml`, `values.schema.json`, `CHANGELOG.md` (new) |
| T3.3 | CI step: the versions in `worker/pyproject.toml`, `stafett_worker.__version__`, and `Chart.yaml` (`version`, `appVersion`) agree | T3.2 | The step's command fails on a planted mismatch and passes without it | done: 7f6a670 | Sonnet | `.github/workflows/ci.yml` |
| T3.4 | Dependabot or Renovate for base images, `uv.lock`, and Actions. Parked if D6-T holds | D1 | First update PR opens | dropped: parked until a go (D6-T) | Sonnet | `.github/dependabot.yml` (new) |
| T3.5 | Base images pinned by digest; `USER 10001`, not `USER app`. Also the T1.15 grammar slip at `docs/deployment.md:65` | T1.13 | `rg -c '@sha256:' deploy/Dockerfile` prints 2; the image builds and `id` in it prints uid 10001 | done: dcead21 | Sonnet | `deploy/Dockerfile`, `docs/deployment.md` |
| T3.6 | CI runs the image with `--read-only --cap-drop ALL` in its smoke steps | T3.5, T3.3 | CI's image job is green | done: aa72855; CI run 47284289128 is green | Sonnet | `.github/workflows/ci.yml` |
| T3.7 | Release workflow draft. On a `v*` tag: check the versions against the tag; build `linux/amd64` and `linux/arm64` with SBOM and provenance; push `ghcr.io/janbjorge/stafett:X.Y.Z` and `latest`; `helm push` to `oci://ghcr.io/janbjorge/charts`; draft a GitHub release from the CHANGELOG section | D1, T3.6 | jb reviewed the draft; `docker buildx build --platform linux/amd64,linux/arm64 -f deploy/Dockerfile .` builds | done: 3ffd679; jb accepted it as drafted | Sonnet | `.github/workflows/release.yml` (new) |
| T3.8 | cosign signing and a Trivy gate in the release workflow. Parked if D6-T holds | T3.7 | jb reviewed the draft | dropped: parked until a go (D6-T) | Sonnet | `.github/workflows/release.yml` |
| T3.9 | Depend on a released pgqueuer, not its main branch. jb cuts a pgqueuer release with what T2.5 needed | T2.5 | `rg 'git+' worker/pyproject.toml` finds nothing; worker tests for pgqueuer pass | done: 2eacf2b; pgqueuer 2.3.0 from PyPI, whose tag is `dee4f0e` | jb, Sonnet | `worker/pyproject.toml`, `worker/uv.lock`, `deploy/Dockerfile` |
| T3.10 | CI warnings: `astral-sh/setup-uv` ignores its `python-version-file` input (uv reads `worker/.python-version` itself); `actions/checkout@v4`, `astral-sh/setup-uv@v6`, `docker/setup-buildx-action@v3`, `docker/build-push-action@v6`, and `azure/setup-helm@v4` target the deprecated Node.js 20. Both workflows move to the current majors; jb approves the version lookup | T3.7 | A CI run shows no "Node.js 20" or "Unexpected input" annotation | done: 61dcc10; CI run 47287194183 is green with no annotation | Sonnet | `.github/workflows/ci.yml`, `.github/workflows/release.yml` |

**Gate:** jb approved the T3.7 draft. T3.1 is green, unless D6-T parked it.

### Phase 4: managed Postgres

| ID | Task | Needs | Done when | Status | Owner | Files |
|---|---|---|---|---|---|---|
| T4.1 | Run setup, enqueue, verified delivery, and a restart on a managed Postgres jb already has access to, if any, over a direct connection (D4). It does not block launch | phase 2 | One line per provider in `docs/deployment.md`: works, or the limit | dropped: users run their own Postgres; Stafett needs only a direct connection (D4 amended) | main session | |

### Phase 5: docs

Docs go to 4 pages (D6-S), one page per commit.

| ID | Task | Needs | Done when | Status | Owner | Files |
|---|---|---|---|---|---|---|
| T5.1 | `docs/reference.md` from `api-reference.md` and `configuration.md`; every link updated (D6-S) | phase 1, D6-S | `rg -l 'api-reference\.md\|configuration\.md' docs README.md deploy examples` finds nothing | done: 3c05d6c | Sonnet | `docs/*.md`, `README.md`, chart `README.md`, `values.yaml` |
| T5.2 | `how-it-works.md`: retries, the delivery guarantee, and what Stafett stores go into `reference.md`; "The pieces" goes into `README.md`; the file is deleted | T5.1 | `rg -l 'how-it-works' docs README.md deploy` finds nothing | done: 01474b9 | Sonnet | `docs/*.md`, `README.md` |
| T5.3 | `troubleshooting.md` goes into `operations.md` | T5.2 | `rg -l 'troubleshooting\.md' docs README.md deploy` finds nothing | done: 3dff3f6 | Sonnet | `docs/troubleshooting.md`, `docs/operations.md`, `docs/deployment.md`, `README.md` |
| T5.4 | `when-not-to-use.md` becomes a README section. Its first bullet (enqueue inside your own transaction) points Python apps on pgqueuer to the T5.8 recipe | T5.3, T5.8 | `rg --files docs` lists 4 files | done: 5b27dab | Sonnet | `docs/when-not-to-use.md`, `README.md` |
| T5.5 | `docs/operations.md:66-68` already says a replay fails while a newer job with the same dedupe key is queued or in flight. A test backs it: `pgq requeue` fails and the dead job stays replayable, then succeeds once the newer job is done. Rewrap `operations.md:63` | T5.3 | `uv run pytest tests/dataplane/test_pgq_tools_pg.py -q` passes with the new test | done: 99b6684 | Sonnet | `docs/operations.md`, `tests/dataplane/test_pgq_tools_pg.py` |
| T5.6 | Docs use the published coordinates. Today `docs/deployment.md:33` and the chart README install an image that is not published | T6.1 | `rg 'build:' examples/quickstart` finds nothing | done: dbbcd71 | Sonnet | `examples/quickstart/docker-compose.yml`, `docs/*.md`, chart `README.md` |
| T5.7 | `SECURITY.md` that points to GitHub's private vulnerability reporting | phase 1 | `test -s SECURITY.md` | done: a724ad5 | Sonnet | `SECURITY.md` (new) |
| T5.8 | In-transaction enqueue recipe (D7): a section of `docs/reference.md` shows a Python app enqueueing a delivery with pgqueuer's `Queries.enqueue` inside its own transaction (schema `stafett`, the v3 envelope, a `uuid7` `msg_id`). ADR 0001 amended: Python apps get transactional enqueue | T2.5, T5.2 | `uv run pytest tests/test_recipe_pg.py -q` passes: the snippet enqueues in a transaction and the deliver role delivers it | done: 758539e | Sonnet | `docs/reference.md`, `tests/test_recipe_pg.py` (new), ADR 0001 |

**Gate:** `docs/getting-started.md` runs as written against the published
image (T6.2).

### Phase 6: launch

Every step here is visible outside. jb approves each one.

| ID | Task | Needs | Done when | Status | Owner | Files |
|---|---|---|---|---|---|---|
| T6.1 | Tag `v0.1.0`; publish the image and the chart, still private | phase 2, phase 3, T5.8 | `docker manifest inspect ghcr.io/janbjorge/stafett:0.1.0` and `helm show chart oci://ghcr.io/janbjorge/charts/stafett-worker --version 0.1.0` work after `docker login ghcr.io` | done: tag `v0.1.0` on 1edd116, release run 47297022652; the image has amd64 and arm64 | jb | |
| T6.2 | Install from the published artifacts on a clean machine: Compose and kind | T6.1 | Verified delivery on both | done: Compose with the private `v0.1.0` image: 202, a verified delivery, a dead job, a replay. kind: the chart installed from OCI as documented into a namespace that enforces `restricted`, a verified delivery, then `helm upgrade --reset-then-reuse-values`. The private image was side-loaded (`docker save --platform linux/arm64` + `kind load image-archive`) | main session | |
| T6.3 | List the chart on Artifact Hub. Parked if D6-T holds | T6.1 | The listing is live | dropped: parked until a go (D6-T) | jb | |
| T6.4 | Announcement drafts (no pgqueuer recipe, D7 amended): pgqueuer README and docs, Show HN, r/PostgreSQL, r/selfhosted | T6.2, T6.5, T6.9, T6.10 | jb posted them | todo | main session drafts, jb posts | |
| T6.5 | Launch: jb makes both ghcr packages public (a public package cannot go private again), publishes the draft release, and makes this repository public (D1 amended): jb changes its visibility and turns on private vulnerability reporting (SECURITY.md sends reports there) and Discussions (T6.6). Before that, `AGENTS.md:27` and `README.md:109` stop calling `notes/` internal and never published | phase 3 | `docker pull ghcr.io/janbjorge/stafett:0.3.0` works without login; the repository is public; its Security tab offers "Report a vulnerability" | doing: jb made the repository public on 2026-12-05; c260f93 fixes `AGENTS.md` and `README.md`; 2026-12-06: the repository description and topics are set, Discussions are on, the `v0.4.0` release is published, and the image and chart pull without a login; left for jb: private vulnerability reporting, the old drafts deleted | jb, main session | `AGENTS.md`, `README.md` |
| T6.6 | Pin a GitHub Discussion, "Running Stafett? Say hello" (D2) | T6.5 | The Discussion is pinned | todo | jb | |
| T6.7 | v0.2.0, so the published chart carries the T5.6 README: every version line moves to 0.2.0 (pyproject, `__version__`, `uv.lock`, Chart `version` and `appVersion`, a CHANGELOG section, the quickstart image tag, the docs' `--version` and version examples). CI's "Versions agree" step also checks the docs and quickstart pins | T6.2 | The step fails on a planted docs mismatch and passes without it; `rg '0\.1\.0'` outside `notes/`, `CHANGELOG.md`, and `uv.lock` finds nothing | done: c613cbf; tag `v0.2.0`, release run 47310489035; the published chart's README installs from OCI | Sonnet | `.github/workflows/ci.yml`, `worker/pyproject.toml`, `worker/src/stafett_worker/__init__.py`, `worker/uv.lock`, `deploy/helm/stafett-worker/Chart.yaml`, `CHANGELOG.md`, `docs/deployment.md`, `docs/reference.md`, `deploy/helm/stafett-worker/README.md`, `examples/quickstart/docker-compose.yml` |
| T6.8 | One static page for stafett.dev in the portal's original theme (`0df3aad`: `site.css`, `theme.js`, `landing.html`): what Stafett is, how delivery works, the quickstart, when not to use it, and a section for destination operators who see the `Stafett/x.y` User-Agent. Every claim comes from README.md or docs/. No build, no htmx | T6.2 | jb approved the rendered page | done: 514b937; jb reviews it with the docs under T6.10 | Sonnet | `site/index.html`, `site/site.css`, `site/theme.js`, `site/favicon.svg` |
| T6.9 | GitHub Pages deploys `site/` to stafett.dev on push to `main`; jb enables Pages, points the DNS, stops the Fly app `stafett`, and removes the secret `FLY_API_TOKEN` | T6.10 | https://stafett.dev serves the page | done: 3971629 splits build and deploy (actions/deploy-pages#451); run 47559843632 deployed; https://stafett.dev serves the page with a Let's Encrypt certificate and HTTP redirects to HTTPS (2026-12-06); jb still retires Fly | Sonnet, jb | `.github/workflows/pages.yml` (new) |
| T6.10 | The docs on stafett.dev, so readers never need GitHub to learn Stafett (jb). `site/build.py` renders `docs/*.md` into the site's theme at build time (Python-Markdown, pinned, run with `uv run --no-project --with`), rewrites links between docs pages, sends other repository links to GitHub, and fails on a broken anchor. The Pages workflow deploys the build; CI builds it on every push. The landing page links to the docs pages on the site | T6.8 | `site/build.py` exits 0 and fails on a planted broken anchor; CI runs it; jb approved the rendered docs pages | done: 4ccd1d6; jb's remaining site feedback is T6.13 | Sonnet | `site/build.py`, `site/docs.html`, `site/site.css`, `site/index.html`, `.gitignore`, `.github/workflows/pages.yml`, `.github/workflows/ci.yml` |
| T6.11 | Withdraw the pgqueuer recipe (D7 amended): Stafett is the abstraction over pgqueuer, so the docs and the site show no code that needs pgqueuer. Remove `docs/reference.md`'s "Enqueue in your own transaction" and every pointer to it, delete `test_recipe_pg.py`, amend ADR 0001, and point to pgqueuer's own docs in one sentence | T6.10 | `rg 'enqueue-in-your-own-transaction\|from_asyncpg_connection' docs README.md site` finds nothing; the site build passes | done: bbe0b80 | Sonnet | `docs/reference.md`, `README.md`, `site/index.html`, `worker/tests/test_recipe_pg.py`, `notes/decisions/0001-self-hosted-on-the-customers-postgres.md` |
| T6.12 | The site opens in the light theme, whatever the OS prefers; the visitor's choice sticks across pages and visits (localStorage) (jb) | T6.8 | `rg prefers-color-scheme site` finds nothing; a toggled theme survives a reload | done: a1f3813 | Sonnet | `site/theme.js`, `site/site.css` |
| T6.13 | Redraw the two site charts (jb: the layout is weird, the arrows are not ideal, the colors are unexplained): one grid, straight orthogonal arrows from edge to edge, no crossings, labels off the lines, and a legend for every color. A replay goes back to queued, as `pgq requeue` says; the docs' diagram is corrected to match | T6.12 | Rendered in light, dark, and narrow; jb approved | blocked: landed 6aa0634; jb's look is deferred (2026-12-04) | Sonnet | `site/index.html`, `site/site.css`, `docs/reference.md` |
| T6.14 | Mount pgqueuer's dashboard router (`pgqueuer.web.create_web_router`, `include_sse=False`) at `/dashboard` and its Prometheus router (`pgqueuer.metrics.fastapi.create_metrics_router`) at `/metrics` in the `enqueue` app, on `app.state.pgq_queries` pinned to `ENGINE`. No auth (jb). The dashboard stays out of the OpenAPI schema. ADR 0004 and AGENTS.md amended | T6.13 | Tests: `/dashboard/` and `/metrics` answer `200` against Postgres, and `/openapi.json` lists neither; the image builds | done: 43de275 | Sonnet | `worker/pyproject.toml`, `worker/uv.lock`, `worker/src/stafett_worker/main.py`, `worker/src/stafett_worker/api.py`, `worker/tests/test_api_pg.py`, `AGENTS.md`, `notes/decisions/0004-pgqueuer-owns-queue-state-and-the-http-contract.md` |
| T6.15 | The docs and the site teach Stafett's own surface: `/dashboard` and `/metrics` replace every `pgq` command (list dead jobs, why a job failed, replay, backlog, workers) | T6.14 | `rg -n '\\bpgq\\b' docs site README.md` finds only what jb keeps; the site build passes | done: 6896901; only the two pgq autovac lines remain, for jb | Sonnet | `docs/operations.md`, `docs/getting-started.md`, `docs/reference.md`, `docs/deployment.md`, `README.md`, `site/index.html`, `deploy/helm/stafett-worker/templates/NOTES.txt`, `deploy/helm/stafett-worker/README.md` |
| T6.16 | `setup` also applies pgqueuer's autovacuum settings (`optimize_autovacuum()`), so the docs drop `pgq autovac`. Log pruning stays the SQL in the docs (jb: keep it simple) | T6.15 | A test shows the settings on `stafett.pgqueuer` after `setup`; `rg '\\bpgq\\b' docs site README.md` finds nothing | done: 80cabc0 | Sonnet | `worker/src/stafett_worker/schema.py`, `worker/tests/test_schema_pg.py`, `docs/operations.md` |
| T6.17 | v0.3.0: every version line moves to 0.3.0, with a CHANGELOG section for the dashboard, metrics, and setup's autovacuum settings; jb tags `v0.3.0` after CI is green | T6.16 | CI's "Versions agree" passes on 0.3.0; `rg '0\\.2\\.0'` outside `notes/`, `CHANGELOG.md`, and `uv.lock` finds nothing | done: tag `v0.3.0` on 38f0e45, release run 47339765254; the image has amd64 and arm64 | Sonnet | `worker/pyproject.toml`, `worker/src/stafett_worker/__init__.py`, `worker/uv.lock`, `deploy/helm/stafett-worker/Chart.yaml`, `CHANGELOG.md`, `docs/deployment.md`, `docs/reference.md`, `deploy/helm/stafett-worker/README.md`, `examples/quickstart/docker-compose.yml` |
| T6.18 | Raise the pin to `pgqueuer[web]>=2.3.1` once pgqueuer releases PR #1248 (the dashboard's requeue answers `409` on an active dedupe key instead of `500`); the operations doc's replay paragraph and `test_pgq_tools_pg.py` follow | T6.16 | The dedupe-conflict replay shows the dashboard's `409` message in a live run | done: 9a72092; live run: 409 "Requeue refused: …", the job stays failed | Sonnet | `worker/pyproject.toml`, `worker/uv.lock`, `worker/tests/dataplane/test_pgq_tools_pg.py`, `docs/operations.md` |

**Gate:** T6.2 passes.

### Phase 7: validation (90 days from T6.4)

| ID | Task | Needs | Done when | Status | Owner | Files |
|---|---|---|---|---|---|---|
| T7.1 | Add one row a week to section 6 | T6.4, T6.6 | 13 rows | todo | main session | |
| T7.2 | Go or kill | T7.1, D8 | Decision written in section 2 | todo | jb | |

### Phase 8: Helm and Compose users love (jb, 2026-12-05)

jb: Helm and Compose "shall be a dream to work with". The chart is renamed
before launch, while its packages are private and nobody installs it. The
docs keep `--version 0.3.0` until T8.13 publishes `charts/stafett` 0.4.0.

| ID | Task | Needs | Done when | Status | Owner | Files |
|---|---|---|---|---|---|---|
| T8.1 | Rename the chart `stafett-worker` to `stafett`: `deploy/helm/stafett/`, `oci://ghcr.io/janbjorge/charts/stafett`, helpers prefixed `stafett.`, plus `nameOverride` and `fullnameOverride` as `helm create` does. The docs install release `stafett` from Secret `stafett`. The Python package keeps its name | T6.17 | `helm template stafett deploy/helm/stafett` names `stafett-enqueue` and `stafett-deliver`; `rg stafett-worker` outside `notes/`, `CHANGELOG.md`, and `worker/` finds nothing | done: 353661f | Sonnet | `deploy/helm/stafett/**`, `docs/deployment.md`, `docs/operations.md`, `docs/reference.md`, `.github/workflows/ci.yml`, `.github/workflows/release.yml` |
| T8.2 | Point the chart at Secrets users already have: `database.existingSecret` (required) and `database.key` (default `DATABASE_URL`); `signing.existingSecret` (default: the database Secret) and `signing.key` (default `STAFETT_SIGNING_SECRET`, optional). Replaces `secret.existingSecret`. The chart README shows a CloudNativePG `<cluster>-app` Secret, key `uri` | T8.1 | `helm template` with `database.existingSecret=pg-app,database.key=uri` reads `DATABASE_URL` from `pg-app`/`uri` in all three containers; the schema rejects `secret` | done: 5042b6c | Sonnet | `deploy/helm/stafett/**`, `docs/deployment.md`, `.github/workflows/ci.yml` |
| T8.3 | The pod settings users expect, on both roles: `podAnnotations`, `podLabels`, `affinity`, `topologySpreadConstraints`, `priorityClassName`, and `image.digest` (wins over the tag) | T8.2 | `helm template` renders each on both Deployments; `helm lint --strict` and `kubeconform -strict` pass | done: 65c02ce | Sonnet | `deploy/helm/stafett/**` |
| T8.4 | Prometheus and disruptions: `metrics.serviceMonitor.enabled` (off by default; `labels`, `interval`, `scrapeTimeout`) renders a ServiceMonitor for the enqueue Service's `/metrics`; each role gets a PodDisruptionBudget (`maxUnavailable: 1`) when its replicas exceed 1 | T8.3 | `helm template` renders the ServiceMonitor only when enabled and a PDB only above 1 replica | done: 2b936ad | Sonnet | `deploy/helm/stafett/**`, `docs/operations.md` |
| T8.5 | `networkPolicy.enabled` (off by default): enqueue accepts port 8000 only from `networkPolicy.from` (NetworkPolicy peers; empty means the release namespace); deliver accepts nothing. Egress stays open. And `helm test`: a hook Pod calls the enqueue Service's `/healthz` under the `restricted` profile | T8.4 | `helm template` renders both policies only when enabled; `helm test` passes on kind | done: 04f6170; helm test passed on kind (T8.7) | Sonnet | `deploy/helm/stafett/**`, `docs/deployment.md` |
| T8.6 | Chart metadata and README: `home`, `sources`, `icon`, `keywords`, `kubeVersion`; README sections for Secrets, metrics, NetworkPolicy, `helm test`, and secret rotation (`kubectl rollout restart`); docs links go to stafett.dev | T8.5 | `helm lint --strict` prints nothing at INFO | done: 4fecdfb | Sonnet | `deploy/helm/stafett/Chart.yaml`, `deploy/helm/stafett/README.md`, `docs/deployment.md` |
| T8.7 | kind run of the packaged chart (main session): a `restricted` namespace, a Postgres Secret with key `uri`, 2 replicas each, NetworkPolicy on, a verified delivery, `helm test` | T8.6 | All pass; the result goes in this row | done: kind v1.37, restricted namespace, Secret pg-app key uri, 2 replicas each: install --wait, helm test Succeeded, enqueue from the allowed namespace 202 and the receiver logged verified, a Pod in another namespace timed out, both PDBs | main session | |
| T8.10 | The quickstart is one file anyone can download: `examples/quickstart/compose.yaml` with the receiver inlined as a Compose `configs` block, healthchecks so `docker compose up --wait` returns when a request can succeed. The site serves it at `/quickstart/compose.yaml`; the docs start with `curl -fsSLO` and `docker compose up --wait` | T6.17 | From an empty directory holding only the file, `up --wait` exits 0, the enqueue gets `202`, and the receiver logs `verified` | done: 267f913; live: up --wait from an empty directory, 202, the receiver logged verified | Sonnet | `examples/quickstart/**`, `site/build.py`, `site/index.html`, `docs/getting-started.md`, `docs/deployment.md`, `README.md`, `.github/workflows/ci.yml` |
| T8.11 | Production Compose for one host and your own Postgres: `deploy/compose/compose.yaml` (`setup`, `enqueue`, `deliver`), `.env.example`, restart policies, the enqueue healthcheck, loopback port, `up -d --wait`, upgrade by tag then `pull` and `up`, `--scale deliver=N`. Docs' "Docker Compose" teaches it; the site serves it at `/production/` | T8.10 | Against a Postgres container, `up -d --wait` exits 0 and an enqueue gets `202`; CI's version check covers its tag | done: d9ad68d; live: up -d --wait, 202, --scale deliver=2 | Sonnet | `deploy/compose/**`, `docs/deployment.md`, `site/build.py`, `.github/workflows/ci.yml` |
| T8.12 | CI runs both Compose files on the image it builds: the quickstart to a verified delivery, the production file to a `202` | T8.11 | A CI run is green with both steps | done: fb0dec5 and 9d68716; CI run 47559843640 is green with both steps | Sonnet | `.github/workflows/ci.yml` |
| T8.13 | v0.4.0: every version line moves to 0.4.0, with a CHANGELOG section for the chart rename, its new values, and the Compose files; jb tags `v0.4.0` | T8.7, T8.12 | CI's "Versions agree" passes on 0.4.0 | done: 7815202; CI run 47658034189 is green; `v0.4.0` tagged, release run 47658298487 is green, and the release is published (2026-12-06) | main session, jb | the T6.17 files under their new paths |

### Parked until a go in T7.2

Opt-in API authentication (ADR 0004). SQL enqueue. Dashboard and portal
accounts. License keys, usage reporting, billing. `pgq web` in the image
(needs pgqueuer's `web` extra). Anything cut in phase 1 that users ask for.
From D6-T: cosign signing and the Trivy gate (T3.8), Dependabot (T3.4),
Artifact Hub (T6.3), the kind CI test (T3.1), `edge` images on every push.

## 4. Rules for every worker

1. **`AGENTS.md` applies in full.** Read its Invariants before any change.
2. **No commit, push, tag, or publish without jb's word.** No AI
   attribution in commits.
3. **Outside steps are drafted first.** Repository or package visibility,
   Artifact Hub, posts, issues: show the draft, act on approval.
4. **One bug, one commit, one test.** The test fails without the fix and
   passes with it. Report both runs.
5. **Tests are scoped.** Run only the files that cover the change, never
   the whole suite. Postgres tests use testcontainers. No mocks.
6. **Every number names its command.** State only numbers seen in output.
7. **A behaviour change updates `docs/`** in the same commit.
8. **ADRs follow `decisions/README.md`.**
9. **Smallest diff.** A known limit gets a `shortcut:` comment.
10. **Search with `rg`**, not `grep`, `find`, or `ls`.

## 5. From a task row to a build

A row is not buildable yet. The main session turns it into a work order
when its needs are met.

**Ready check. All five hold before a worker starts:**

1. `uv run notes/progress.py` lists the task under "Ready now".
2. "Done when" is one command that fails now and passes when done.
3. The change fits one worker: at most 3 source files plus their tests,
   about 300 lines. Larger: split the row first.
4. The files it may touch are in the "Files" column. There, `src/` is
   `worker/src/stafett_worker/`, `tests/` is `worker/tests/`, and `templates/`,
   `values.yaml`, `values.schema.json`, `Chart.yaml`, and "chart `README.md`"
   are under `deploy/helm/stafett-worker/`.
5. No running task touches those files.

**Steps:**

1. The main session writes the failing test (point 2).
2. The main session fills the brief and starts one worker, with the model
   set to Sonnet. Judgement stays with the main session: it writes the
   failing test and the spec, so the brief is exact. A row that needs more
   judgement than that is split first.
3. The worker builds, runs the command, and reports.
4. The main session reruns the command, reads the diff, and compares
   `git diff --stat` with the allowed files. A report is not proof.
5. Pass: set the status to `done`. Fail: one follow-up to the same worker
   with the failing output. A second fail returns the task to the main
   session to cut smaller.

Two workers run at once only when their file lists do not overlap. Each
then gets its own worktree as a sibling directory (`../stafett-<task>`),
never inside the repository.

**Brief. Copy into the worker's prompt and fill the brackets:**

    Task [ID] from notes/roadmap.md, in [path].
    Read first: AGENTS.md, notes/roadmap.md section 4, [ADR or doc].
    Build: [the task row's text].
    Done when this passes: [the one command].
    You may change only: [the row's Files cell].
    Do not: commit; push; change the test. If the test is wrong, stop
    and say why.
    Report back: files changed, each command run with its output, numbers
    only from command output, what you did not check.

A worker does not edit this file.

## 6. Validation log

One row a week from launch (T7.1). The gate is in `product-direction.md`.

| Week | Date | Stars | Issues from strangers | Reported deployments | ghcr pulls | Source |
|---|---|---|---|---|---|---|

## 7. Session protocol

**Start:**

1. Read sections 1 and 2.
2. Run `git status --short` and compare with section 1.
3. Run `uv run notes/progress.py` and take a task from "Ready now".

**End:**

1. Set the status and owner of every task touched.
2. Rewrite section 1.
3. Move answered decisions to "Decided", with the date.
4. Add one line to section 10.
5. Store facts worth keeping across sessions in rekal.
6. `uv run notes/progress.py --check` passes.

## 8. Where things live

| What | Where |
|---|---|
| Worker (`enqueue`, `deliver`, `setup`) | `worker/src/stafett_worker/` |
| Worker tests (`*_pg.py` need Docker) | `worker/tests/`, `worker/tests/dataplane/` |
| Images | `deploy/Dockerfile` |
| Helm chart | `deploy/helm/stafett-worker/` |
| Quickstart | `examples/quickstart/` |
| Progress view of this file | `uv run notes/progress.py` (`--watch` redraws, `--check` finds broken references, `--selftest` tests the parser) |
| CI | `.github/workflows/ci.yml` |
| Public docs (read in the repository; no site) | `docs/`, `README.md` |
| Hosted build, old ADRs 0001-0049, old notes | `git show a576927:<path>` |
| Portal and stafett.dev site, last version | `git show 0df3aad:<path>` |

## 9. Done so far

| Date | What | Record |
|---|---|---|
| 2026-10-24 | Pivot to self-hosted; ADRs reset to a new 0001 set | `b61099b`, `44c144f` |
| 2026-10-24 | E1: data plane schema through `pgq upgrade` | CI green at `ded23a1` |
| 2026-10-24 | E2: enqueue API and delivery, end-to-end test | CI green at `5566d8f` |
| 2026-10-24 | E4: hosted relay and billing cut | `0800374` |
| 2026-10-25 | E3: license keys and usage reporting built, then dropped from the MVP | `3359b53`, `89af604` |
| 2026-10-25 | ES: simplification; `backend/` is `portal/`; pure delivery policy | `4914cc1` |
| 2026-10-25 | Mutation audit: 46 breaks, 43 caught, 2 holes closed | `6bd4b91` |
| 2026-10-25 | E5 (rescoped): quickstart on the home page, consent, staff overview | `4871dcc` |
| 2026-10-26 | Worker image in CI, quickstart Compose, Kubernetes manifest, Helm chart | `5ec80be` to `c8a65d7` |
| 2026-11-03 | Raw-body enqueue, optional signing, one image per role, chart tested on k3s, site on Fly with docs and `/charts` | `3d0864a`, `8b4228f`, `2930ab5`, `a538df7`, `9c2f427` |
| 2026-11-04 | Docs corrected against the worker; Postgres 14 or later | `67977a2`, `4ba9140` |
| 2026-12-03 | Portal and site deleted (T1.1): 85 files removed, both images still build | `ea87399` |
| 2026-12-03 | Phase 1, cut to the core: 22 one-commit rows by Sonnet workers. Lines (`git grep -c ''`, `0df3aad` to `df3a991`): worker/src 1,261 to 906, worker/tests 1,717 to 1,699, docs 1,119 to 1,021, deploy 659 to 470, examples 278 to 107, portal 12,015 to 0; all but notes 17,259 to 4,335. Settings 11 to 5; images 2 to 1 | `30302d4` to `df3a991` |
| 2026-12-03 | Phase 2, fix the core: 10 rows by Sonnet workers, each with a test that fails without its fix (T2.11 dropped, T2.12 added after T2.5 broke the image build). No destination URLs in logs, no password in a settings error, no response body read, one deadline per attempt, `/healthz` checks Postgres, deliver exits on a dead LISTEN, PGQUEUER_* cannot change the schema, pgqueuer main | `79272aa` to `f98600d` |

## 10. Session log

| Date | Session did | Left open |
|---|---|---|
| 2026-12-03 | Read notes, ADR 0001, git log, issues, and rekal after four quiet weeks. Rewrote this file as the master plan. Code audit: worker read in full, deploy and portal by two Opus agents, main findings re-checked; cut list D6 and phases 1 and 2 written from it. jb: the portal dies; T1.1 done, not committed. Market review by a sub-agent, written up as D7 and D8. `notes/progress.py` adopted from lazyFPL; readiness now comes from "Needs". Tasks split into one-commit Sonnet rows with a "Files" column jb answered D1 to D8, as recommended except D8 (keep 500 stars). Committed `ea87399` (T1.1) and `d22fd16` (plan). T0.1 (Apache-2.0) and T0.2 done Phase 1 done by Sonnet workers in worktrees (22 rows); quickstart checked by hand, including a Postgres restart jb pushed phase 1; CI green. Phase 2 done the same way, pgqueuer moved to main (D3 amended); quickstart gate checked by hand | Push phase 2 for CI; T3.9 needs a pgqueuer release; Fly and Logfire cleanup |
| 2026-12-03 to 2026-12-04 | Phase 3 (T3.2, T3.3, T3.5, T3.6, T3.7 draft) and phase 5 (all but T5.6) by Sonnet workers in worktrees; docs cut to 4 pages. Pushed through `bbcd646` on jb's word; CI green. pgqueuer 2.3.0 turned out to be on PyPI: T3.9 moved to it | jb reviews release.yml (T3.7); T3.10 lookup; T6.5 |
