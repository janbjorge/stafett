# Stafett master plan and tracker

**Goal** (from `product-direction.md`): publish the free self-hosted worker,
then learn within 90 days whether people adopt it. Go: at least 10 reported
deployments, issues from strangers, and 500 stars. Kill: fold
`stafett.deliver` into pgqueuer. D8 revisits these numbers.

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

- **Updated:** 2026-12-03.
- **Stage:** no build work since 2026-11-04 (last commit `0df3aad`, CI
  green). Code audit done on 2026-12-03: the worker was read in full, the
  deploy files and the portal by two Opus agents. The main findings were
  re-checked by hand or by a test run. Direction from jb: cut the code to a
  core first, then fix what remains. Nothing is
  ready: every open task waits on a decision, directly or through phase 1.
- **Next action:** jb answers D1 to D8 (for D6, items B to V). Then the
  rest of phase 1.
- **For jb, outside the repo:** the Fly app `stafett` still serves its last
  deploy of stafett.dev, and nothing updates it now. Stop the app, remove
  the repository secret `FLY_API_TOKEN`, and decide on the domain. The
  ignored file `portal/.logfire/logfire_credentials.json` holds a Logfire
  credential: revoke it or keep it, then delete `portal/` (only ignored
  local files are left there).
- **In progress:** none.
- **Not committed:** T1.1 (85 files deleted, 20 changed; `git status`),
  this file, `notes/README.md`, and `notes/progress.py`.
- **Earlier handoff text:** `git show 0df3aad:notes/roadmap.md`. The
  hosted build is frozen at `a576927`.

## 2. Decisions

Open, waiting for jb:

**D1. License and who can see the code.** `LICENSE` says "all rights
reserved" (#14), so nobody may legally run the image. Launch waits on
this. The notes disagree: ADR 0001 and `release-plan.md` propose a public
repository under Apache-2.0. On 2026-11-03 jb leaned toward a private
repository with a free-use licence for the image only.

- Public repository, Apache-2.0. Platform teams can read what they run,
  and strangers can star and file issues. Cost: anyone may fork, and a
  later paid feature needs its own private package. The git history holds
  hosted-era pricing, legal drafts, and competitor notes (`a576927`).
- Private repository, public image and chart, short free-use licence. Cost:
  the quickstart needs standalone files, and the validation gate cannot be
  measured as written: no stars, no public issues.

With the site deleted, the docs are readable only in the repository.

I recommend: public, Apache-2.0, as a new repository with one fresh first
commit. This repository stays private as the archive.

**D2. How deployments are counted.** The worker sends nothing home (ADR
0001 rule 4). We learn of a deployment only when someone tells us.

- A pinned GitHub Discussion ("Running Stafett? Say hello"), plus the ghcr
  pull count as a rough signal. Needs a public repository.
- A short form on a website. Cost: the site is deleted, and a form
  collects personal data.

I recommend: the Discussion plus pull counts, read once a week (section 6).

**D3. pgqueuer 2.x before the first release.** The worker is locked to
pgqueuer 1.6.0 (`worker/uv.lock:440`). pgqueuer is at 2.2.0. Notes from the
pgqueuer work say the November connection-failure fixes (#1120 health
check, #1169 poll retry) are in 2.x; T2.4 checks this. An upgrade after
launch makes every early user run `setup` again.

I recommend: upgrade now, after the cuts (T2.4, T2.5). Nobody runs Stafett yet, so a schema
change costs nothing today.

**D4. Managed Postgres tests.** The old next action was a test on
Supabase, Neon, and RDS. That needs accounts in jb's name and may cost
money.

- Test all three before launch.
- Launch on self-run Postgres 14 to 18. Test the managed Postgres jb
  already has access to, if any. The docs list the others as untested.

I recommend: the second. It does not block launch, and the first users
show which providers matter.

**D5. Old branches.** Three local and five remote branches besides `main`.
Six hold nothing that `main` lacks. `main-d11` and
`origin/worktree-joyful-questing-volcano` hold one hosted-era commit each
(August 2026).

I recommend: delete all of them, local and remote. The hosted build stays
readable at `a576927`.

**D6. The core.** The code is far larger than the product. The worker,
which is the product, has 1,261 source lines. The portal had about 5,300 source
and 4,900 test lines; it is deleted (A). Every endpoint we ship is a contract that needs a new version
to break (ADR 0004). So launch with less and add later.

The proposed core: `POST /enqueue` (raw body, `Stafett-Url`,
`Stafett-Header-*`, `Stafett-Dedupe-Key`), signed delivery with retries
and the dead-letter queue, `setup`, replay and inspection with `pgq`, one
image, one Helm chart, one quickstart Compose file, and the docs in the repository.

Cut list. Each cut is its own commit, and git keeps the old code. Veto any
single item:

- **A.** Decided 2026-12-03: the whole portal dies, the site included
  (T1.1).
- **B.** `GET /jobs/{id}` and `DELETE /jobs/{id}`. `pgq` already shows
  and cancels jobs. This removes a hand-written status query and one
  confirmed bug (an id past 64 bits answers 503 "database unavailable").
- **C.** `Stafett-Delay-Seconds`. It is scheduling, not delivery. This
  removes two confirmed bugs: a large value answers 503 or 500, not 422.
- **D.** `STAFETT_BLOCK_PRIVATE_URLS`. It is off by default. It checks DNS,
  then the HTTP client looks the name up again, so a host that changes its
  answer in between gets through. An egress NetworkPolicy does this job.
- **E.** The deliver role's HTTP server. It exists only for a health check.
  If the process exits when delivery stops, Kubernetes or Compose restarts
  it. This also fixes the lost-connection bug.
- **F.** The auth placeholder in the API (`current_caller`).
- **G.** The plain Kubernetes manifest and its drift check. `helm template`
  gives plain YAML.
- **H.** Done with A: the root `docker-compose.yml` ran the portal.
- **I.** The chart's inline-secret mode (`templates/secret.yaml`, the
  checksum annotation). The docs already say to create the Secret yourself.
  Inline mode puts the database password in Helm values and release
  history, and an unsalted hash of it in pod annotations. CI never renders
  it.
- **J.** The `uvicorn[standard]` extras. They pull `watchfiles`,
  `websockets`, `python-dotenv`, and `pyyaml` (`worker/uv.lock:585-941`),
  which the worker never uses. Needs a re-lock, so a network call.
- **K.** Three of the 11 settings: `STAFETT_RETRY_INITIAL_DELAY_SECONDS`,
  `STAFETT_RETRY_BACKOFF_MULTIPLIER`, `STAFETT_HOST`, and the check that
  orders the retry delays (`settings.py:94`).
- **L.** Pre-launch history: the chart 0.1.x upgrade note
  (`docs/deployment.md:201`) and the envelope v1/v2 text
  (`envelope.py:8`). Nothing was ever published.
- **M.** The 51-row old-ADR number table in `notes/decisions/README.md`,
  and `notes/README.md`, which repeats AGENTS.md "Start here". Git keeps
  both.
- **N.** ADR 0006 (Postgres hygiene) and its AGENTS.md line. After B,
  Stafett owns no tables and runs one query of its own (`schema.py:39`).

- **O.** The second image. `--target enqueue` and `--target deliver` differ
  only in `CMD` (`deploy/Dockerfile:52-57`). Ship one image,
  `ghcr.io/janbjorge/stafett`, with the commands `enqueue`, `deliver`, and
  `setup`. Two images replaced `STAFETT_ROLE` because an environment
  variable hid which role ran (`2930ab5`); a command shows in `docker ps`
  and in the pod spec too. One image halves what is published, made public,
  documented, and counted for D2. Amends ADR 0001 rule 1 and two AGENTS.md
  lines.
- **P.** Three more settings: `STAFETT_PORT` (the chart already forbids
  changing it: `values.yaml`, "the probes expect port 8000"),
  `STAFETT_DELIVERY_CONNECT_TIMEOUT_SECONDS` (T2.9's total deadline covers
  it), and `STAFETT_RETRY_MAX_DELAY_SECONDS` (a constant). With D and K,
  five remain: `DATABASE_URL`, `STAFETT_SIGNING_SECRET`,
  `STAFETT_CONCURRENCY`, `STAFETT_DELIVERY_TIMEOUT_SECONDS`,
  `STAFETT_MAX_DELIVERY_ATTEMPTS`.
- **Q.** The `orjson` dependency. It has one use (`envelope.py:62`), and
  `pydantic_core.from_json` does the same. Amends ADR 0007 rule 13. Needs a
  re-lock.
- **R.** The chart values `enqueue.service.type` and `enqueue.service.port`.
  The Service is always ClusterIP on 8000, which replaces T2.11.
- **S.** Docs from 8 pages to 4: `getting-started.md`; `reference.md` (the
  API, configuration, and how retries work); `deployment.md`;
  `operations.md` (with troubleshooting). `when-not-to-use.md` becomes a
  README section. T5.1 to T5.4 do it, one page per commit.
- **T.** A smaller first release. On a tag: build the image for amd64 and
  arm64 with SBOM and provenance, push it and the chart to ghcr, draft a
  GitHub release; the version check is a step there. Parked until a go:
  cosign and the Trivy gate (T3.8), Dependabot (T3.4), Artifact Hub (T6.3), the kind CI
  test (T3.1; T6.2 installs on kind by hand), and `edge` images on every
  push.
- **U.** `notes/release-plan.md` (128 lines) shrinks to coordinates, tags,
  and the chart-version rule; its copy of D1, its supply-chain list, and its
  order of work repeat this file. The superseded ADR 0008 file goes; git
  keeps it at `0df3aad`.
- **V.** `.gitignore`: 225 lines of a generic Python template (Django,
  Flask, Celery, SageMath, Spyder). Keep what this repository produces.

Checked and kept: the header guard (`headers.py`); the envelope version
(`envelope.py:3-5`: replicas of two versions share one queue during an
upgrade); `values.schema.json` (it refuses a misspelt value); the
privileges and coexistence Postgres tests (they back claims in the docs);
optional signing; the dedupe key.

I recommend: B to G and I to V. Keep optional signing (decided 2026-11-03) and the
dedupe key, which goes straight to pgqueuer.

**D7. What launches beyond the core.** A market review on 2026-12-03 (a
sub-agent reading competitors' READMEs, pricing pages, and issue threads; no
buyer interviews) found one clear gap: enqueue in the same transaction as
the app's own write, then signed HTTP delivery. Convoy's blog tells its
users to build an outbox table and a relay in front of its API
(https://www.getconvoy.io/blog/webhooks-with-transactional-outbox). Without
it, Stafett's lead over Svix's open-source server is that it needs no Redis.
Three parked items are candidates; take any:

- **a.** In-transaction enqueue, and lead the launch with it: a
  `stafett.enqueue(...)` SQL function that `setup` installs, or a documented
  pgqueuer recipe for Python. Needs an ADR 0001 amendment and a way to mint
  the message id in SQL. Effort not estimated.
- **b.** `pgq web` in the image, behind required basic auth. Every peer
  ships a UI, and a dead job's reason is only in SQL today (`docs/operations.md:50`).
- **c.** Opt-in shared-token auth on `POST /enqueue`, off by default (ADR
  0004). Every peer's API takes a token. That buyers reject an API without
  one is the reviewer's guess.

The reviewer recommends all three before launch. I recommend a, as the
pgqueuer recipe, which also starts the kill path on day one; b and c stay
parked until users ask, because D6 is about a small core.

**D8. The go and kill numbers.** `product-direction.md` asks for 500 stars
in 90 days. Per the market review (not re-checked), total stars of peers,
an upper bound on their first 90 days: Spooled 86, WebhookX 301 over about
29 months, Outpost 1,097 with a company behind it.

I recommend: 10 reported deployments stays the main signal; issues from
strangers becomes a number, 5; stars become a secondary signal near 150.
Add a fold signal: if most requests ask for portals, tenants, or fan-out,
users want Svix or Outpost. These numbers are judgement, not data. The
answer updates `product-direction.md`.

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
| T0.1 | `LICENSE` and ADR 0001 rule 9 follow D1; close #14 | D1 | `LICENSE` matches D1; ADR amendment appended | todo | jb, main session | `LICENSE`, ADR 0001 |
| T0.2 | Delete the old branches | D5 | `git branch -a` shows only `main` | todo | main session | |

**Gate:** D1 to D6 answered.

### Phase 1: cut to the core (D6)

Each row is one commit for one Sonnet worker. It removes the code and its
tests, updates `docs/`, and appends an ADR amendment where a rule changes.
Rows that share a file are chained through "Needs". When jb vetoes a D6
item, every row tagged with it is dropped, and the next row in the chain
goes on.

| ID | Task | Needs | Done when | Status | Owner | Files |
|---|---|---|---|---|---|---|
| T1.1 | Delete the portal and the site (D6-A): `portal/`, `deploy/fly.toml`, the root `docker-compose.yml`, the portal stages of `deploy/Dockerfile`, the portal and Fly jobs in CI, the portal pre-commit hooks. Docs link to each other with relative links and install the chart from a checkout. ADR 0007 amended, ADR 0008 superseded | D6-A | Both images build; CI and pre-commit YAML parse; `helm lint --strict` passes; `rg -i 'portal\|fly' .github deploy docs` finds nothing | done: not committed | main session | |
| T1.2 | Delete the plain manifest and its drift check (D6-G): `examples/kubernetes/stafett-worker.yaml`, `deploy/helm/check_manifest.py`, the CI step "Chart defaults match the plain manifest", its `.dockerignore` line, the "Plain Kubernetes manifest" section of `docs/deployment.md` | D6-G | `rg -l 'check_manifest\|kubernetes/stafett-worker' .github deploy docs examples .dockerignore` finds nothing | todo | Sonnet | `examples/kubernetes/stafett-worker.yaml`, `deploy/helm/check_manifest.py`, `.github/workflows/ci.yml`, `.dockerignore`, `docs/deployment.md` |
| T1.3 | Delete `GET /jobs/{id}` and `DELETE /jobs/{id}` (D6-B): the routes and `JobStatusResponse` in `api.py`, the status and cancel SQL (`jobs.py:111-205`), their tests. Getting-started step 3 checks the receiver's log instead. ADR 0004 amended | D6-B | `rg '/jobs\|JobStatusResponse\|cancel_job' worker docs` finds nothing; `uv run pytest tests/test_api_pg.py tests/test_end_to_end_pg.py -q` passes | todo | Sonnet | `src/api.py`, `src/jobs.py`, `src/main.py`, `tests/conftest.py`, `tests/test_api_pg.py`, `tests/test_end_to_end_pg.py`, `docs/api-reference.md`, `docs/getting-started.md`, `docs/how-it-works.md`, `docs/operations.md`, ADR 0004 |
| T1.4 | Delete `Stafett-Delay-Seconds` (D6-C): the header in `api.py`, its use in `jobs.py`, the tests, the docs. ADR 0004 and ADR 0006 amended | D6-C, T1.3 | `rg -i 'delay-seconds' worker docs` finds nothing; `test_api_pg.py` and `test_end_to_end_pg.py` pass | todo | Sonnet | `src/api.py`, `src/jobs.py`, `tests/test_api_pg.py`, `tests/test_end_to_end_pg.py`, `docs/api-reference.md`, `docs/configuration.md`, ADR 0004, ADR 0006 |
| T1.5 | Delete the auth placeholder `current_caller` and `Caller` (`api.py:43-57`) (D6-F) | D6-F, T1.4 | `rg 'current_caller\|class Caller' worker` finds nothing; `test_api_pg.py` passes | todo | Sonnet | `src/api.py` |
| T1.6 | Delete `STAFETT_BLOCK_PRIVATE_URLS` (D6-D): `url_safety.py`, its call in `delivery.py:42`, the setting, its wiring in `main.py`, the tests. Docs point to an egress NetworkPolicy. ADR 0001 and ADR 0004 amended | D6-D | `rg -i 'private_urls\|url_safety\|assert_public_url' worker docs deploy` finds nothing; `test_delivery.py` passes | todo | Sonnet | `src/url_safety.py`, `src/delivery.py`, `src/settings.py`, `src/main.py`, `tests/test_delivery.py`, `docs/configuration.md`, `docs/troubleshooting.md`, ADR 0001, ADR 0004 |
| T1.7 | Delete `STAFETT_RETRY_INITIAL_DELAY_SECONDS`, `STAFETT_RETRY_BACKOFF_MULTIPLIER`, `STAFETT_HOST`, and the delay-order check (`settings.py:94`). `main.py` keeps today's defaults (1 s, 2.0, `0.0.0.0`) as constants (D6-K) | D6-K, T1.6 | `rg -i 'INITIAL_DELAY\|BACKOFF_MULTIPLIER\|STAFETT_HOST' worker docs deploy examples` finds nothing; `test_end_to_end_pg.py` passes | todo | Sonnet | `src/settings.py`, `src/main.py`, `tests/test_end_to_end_pg.py`, `docs/configuration.md` |
| T1.8 | Delete `STAFETT_PORT`, `STAFETT_DELIVERY_CONNECT_TIMEOUT_SECONDS`, `STAFETT_RETRY_MAX_DELAY_SECONDS`. `main.py` keeps 8000, 5 s, and 300 s as constants (D6-P) | D6-P, T1.7, T1.2 | `rg -i 'STAFETT_PORT\|CONNECT_TIMEOUT\|RETRY_MAX_DELAY' worker docs deploy examples .github` finds nothing; `test_end_to_end_pg.py` passes | todo | Sonnet | `src/settings.py`, `src/main.py`, `tests/test_end_to_end_pg.py`, `docs/configuration.md`, `values.yaml`, `templates/_helpers.tpl`, `.github/workflows/ci.yml` |
| T1.9 | Deliver runs without an HTTP server and exits non-zero when its delivery loop ends (D6-E). `deliver` becomes `asyncio.run` of the consumer, with no FastAPI or uvicorn; today its one connection (`main.py:71`) dies with Postgres and the process stays up. `api.py` loses `serve_jobs` and the consumer check in `/healthz`. CI's smoke step checks that deliver keeps running instead of calling `/healthz` | D6-E, T1.5, T1.8 | A Postgres test ends the worker's backend with `pg_terminate_backend` and the deliver coroutine raises; `test_end_to_end_pg.py` passes | todo | Sonnet | `src/main.py`, `src/api.py`, `tests/test_deliver_pg.py` (new), `tests/conftest.py`, `.github/workflows/ci.yml` |
| T1.10 | Delete the chart's inline-secret mode (D6-I): `templates/secret.yaml`, the checksum annotations, `secret.databaseUrl`, `secret.signingSecret`. `values.schema.json` requires `secret.existingSecret` | D6-I, T1.8 | `rg -i 'databaseUrl\|signingSecret\|checksum' deploy/helm` finds nothing; `helm lint --strict deploy/helm/stafett-worker --set secret.existingSecret=x` passes | todo | Sonnet | `templates/secret.yaml`, `templates/_helpers.tpl`, `templates/deployment-enqueue.yaml`, `templates/deployment-deliver.yaml`, `values.yaml`, `values.schema.json`, chart `README.md`, `docs/deployment.md` |
| T1.11 | Delete `enqueue.service.type` and `enqueue.service.port`; the Service is ClusterIP on 8000 (D6-R) | D6-R, T1.10 | `rg -n 'service:' deploy/helm/stafett-worker/values.yaml` finds nothing; `helm lint --strict` passes | todo | Sonnet | `templates/service.yaml`, `templates/NOTES.txt`, `values.yaml`, `values.schema.json` |
| T1.12 | The chart's deliver Deployment loses its port and probes; the quickstart's deliver service gets `restart: unless-stopped`; docs stop mentioning deliver's `/healthz` (D6-E) | T1.9, T1.11 | `rg 'Probe\|containerPort' deploy/helm/stafett-worker/templates/deployment-deliver.yaml` finds nothing; `helm lint --strict` passes | todo | Sonnet | `templates/deployment-deliver.yaml`, `templates/_helpers.tpl`, `examples/quickstart/docker-compose.yml`, `docs/deployment.md`, `docs/how-it-works.md`, `docs/operations.md`, `docs/troubleshooting.md` |
| T1.13 | One image (D6-O), part 1: `deploy/Dockerfile` has one final target and no role `CMD`; CI builds one image and runs `setup`, `enqueue`, and `deliver` from it; the quickstart builds once and sets `command:`; the `Role` docstring (`settings.py:12`) | D6-O, T1.12 | `rg -e '--target\|AS (enqueue\|deliver)' deploy .github examples` finds nothing; CI's image job is green | todo | Sonnet | `deploy/Dockerfile`, `.github/workflows/ci.yml`, `examples/quickstart/docker-compose.yml`, `src/settings.py` |
| T1.14 | One image (D6-O), part 2: the chart runs `image.repository` with `args` `enqueue`, `deliver`, and `setup` (the init container); chart version bumped | T1.13 | `helm template x deploy/helm/stafett-worker --set secret.existingSecret=x \| rg 'image: .*stafett-(enqueue\|deliver)'` finds nothing | todo | Sonnet | `templates/_helpers.tpl`, `templates/deployment-enqueue.yaml`, `templates/deployment-deliver.yaml`, `values.yaml`, `Chart.yaml`, chart `README.md` |
| T1.15 | One image (D6-O), part 3: README, docs, AGENTS.md (lines 24 and 60), and an ADR 0001 amendment | T1.14 | `rg 'stafett-enqueue\|stafett-deliver' README.md AGENTS.md docs deploy examples .github` finds nothing | todo | Sonnet | `README.md`, `AGENTS.md`, `docs/*.md`, ADR 0001 |
| T1.16 | `uvicorn` without the `standard` extras (D6-J). The re-lock needs the network | D6-J | `rg '^name = "(watchfiles\|websockets\|uvloop\|httptools)"' worker/uv.lock` finds nothing; `test_end_to_end_pg.py` passes | todo | Sonnet | `worker/pyproject.toml`, `worker/uv.lock` |
| T1.17 | Drop `orjson` (D6-Q): `envelope.py:62` uses `pydantic_core.from_json`, tests use `json`. AGENTS.md style line and ADR 0007 rule 13 amended | D6-Q, T1.16 | `rg -l orjson worker AGENTS.md` finds nothing; `test_envelope.py` and `test_api_pg.py` pass | todo | Sonnet | `worker/pyproject.toml`, `worker/uv.lock`, `src/envelope.py`, `tests/test_envelope.py`, `tests/test_api_pg.py`, `tests/test_end_to_end_pg.py`, `tests/dataplane/test_pgq_tools_pg.py`, `AGENTS.md`, ADR 0007 |
| T1.18 | Delete pre-launch history text (D6-L): the chart 0.1.x upgrade note (`docs/deployment.md:201`) and the envelope v1/v2 text (`envelope.py:8`) | D6-L, T1.17 | `rg '0\.1\.x\|versions 1 and 2' docs worker` finds nothing | todo | Sonnet | `docs/deployment.md`, `src/envelope.py` |
| T1.19 | Delete the old-ADR number table in `notes/decisions/README.md` and `notes/README.md` (D6-M) | D6-M | `rg -c '^\| old ' notes` finds nothing; `test ! -e notes/README.md` | todo | Sonnet | `notes/decisions/README.md`, `notes/README.md` |
| T1.20 | Supersede ADR 0006 (D6-N): its status line, its index row, and the AGENTS.md SQL line it backs | D6-N, T1.3, T1.4, T1.19 | `rg 'ADR 0006' AGENTS.md` finds nothing | todo | main session | ADR 0006, `notes/decisions/README.md`, `AGENTS.md` |
| T1.21 | Shrink `notes/release-plan.md` to coordinates, tags, and the chart-version rule; delete ADR 0008's file and its index row (D6-U) | D6-U, D6-T, T1.20 | `rg 'cosign\|Blocking decisions' notes/release-plan.md` and `rg 0008 notes/decisions/README.md` find nothing | todo | Sonnet | `notes/release-plan.md`, ADR 0008, `notes/decisions/README.md` |
| T1.22 | `.gitignore` keeps only what this repository produces (D6-V) | D6-V | `rg 'Django\|Celery\|Spyder' .gitignore` finds nothing | todo | Sonnet | `.gitignore` |

**Gate:** CI green. Line counts per area before and after, from `wc -l`,
in section 9.

### Phase 2: fix the core

The main session writes each failing test first (section 5), so a
Sonnet worker gets an exact target.

| ID | Task | Needs | Done when | Status | Owner | Files |
|---|---|---|---|---|---|---|
| T2.1 | **High.** Delivery logs every destination URL: httpx2 logs each request at INFO (`httpx2/_client.py:1927`), and `main()` sets the root logger to INFO (`main.py:125` today; checked). Breaks AGENTS.md "never log destination URLs". Set the `httpx2` logger to WARNING | phase 1 | A test runs one delivery with logging at INFO; no log line holds the URL | todo | Sonnet | `src/main.py`, `tests/test_logging.py` (new) |
| T2.2 | Log lines keep their `extra={}` fields (job id, reason), which the default format drops | T2.1 | A test: one delivery's log line has the job id | todo | Sonnet | `src/main.py`, `tests/test_logging.py` |
| T2.3 | A `DATABASE_URL` that fails to parse prints its password in the error (`settings.py:28,36`; checked with a fake value). Likely fix: `hide_input_in_errors=True` on both settings classes | phase 1 | A test: bad URL, no password in the error | todo | Sonnet | `src/settings.py`, `tests/test_settings.py` (new) |
| T2.4 | Read pgqueuer's changes from 1.6.0 to 2.2.x. Write each breaking change that touches `jobs.py`, `main.py`, `consumer.py`, `schema.py`, or the tests into T2.5's brief, with file and line. Confirm that the connection-failure fixes (#1120, #1169) and `shutdown_on_listener_failure` are in 2.2 | D3, phase 1 | The brief lists each change, or says there is none | todo | main session | |
| T2.5 | Upgrade pgqueuer 1.6.0 to 2.2.x, following T2.4's list | T2.4 | `worker/uv.lock` has pgqueuer 2.2.x; `uv run pytest tests/dataplane tests/test_end_to_end_pg.py tests/test_cli_pg.py -q` passes | todo | Sonnet | `worker/pyproject.toml`, `worker/uv.lock`, and the files T2.4 names |
| T2.6 | Deliver exits non-zero when its LISTEN check fails: pgqueuer's `shutdown_on_listener_failure` | T2.5, T1.9 | A Postgres test breaks the listener; the deliver coroutine ends with an error | todo | Sonnet | `src/main.py`, `tests/test_deliver_pg.py` |
| T2.7 | `ENGINE` (`jobs.py:33`) pins every name and the durability. Today pgqueuer reads them from `PGQUEUER_*` (pgqueuer `domain/settings.py:185,226`): `PGQUEUER_DURABILITY=volatile` makes `setup` install UNLOGGED tables that lose jobs on a crash | T2.5 | A test sets both variables; tables stay logged and named as `schema.py:16` expects | todo | Sonnet | `src/jobs.py`, `tests/test_schema_pg.py` |
| T2.8 | Delivery does not read the receiver's response body; only the status counts. Today the whole body is read into memory (`delivery.py:55`; `httpx2/_client.py:1830`) | phase 1 | A test with `httpx2.MockTransport`: a large response body is never read | todo | Sonnet | `src/delivery.py`, `tests/test_delivery.py` |
| T2.9 | An attempt has one total deadline, `STAFETT_DELIVERY_TIMEOUT_SECONDS`. Today the 30 s timeout applies per read, so a slow receiver can hold a slot for a long time | T2.8 | A test: a receiver answers slowly; the attempt fails as retryable at the deadline | todo | Sonnet | `src/delivery.py`, `src/main.py`, `tests/test_delivery.py` |
| T2.10 | The enqueue role's `/healthz` fails when Postgres is unreachable (`api.py:290` never touches the pool): `SELECT 1` with a short timeout | phase 1 | A Postgres test: database down, `/healthz` not 200 | todo | Sonnet | `src/api.py`, `tests/test_api_pg.py` |
| T2.11 | The chart allows only `ClusterIP` for the enqueue Service. `values.schema.json:67` allows `LoadBalancer` for an API with no auth (checked). Drop it if T1.11 is done | phase 1 | `helm template --set enqueue.service.type=LoadBalancer` fails | todo | Sonnet | `values.schema.json` |

Low findings, not tasks yet: a numeric `image.tag` renders as a float
(`values.schema.json:20`); runtime pods hold DDL rights, against ADR 0004
section 10; the 60 s grace period comment assumes a whole attempt fits in
30 s (`values.yaml:45`; T2.9 makes that true); enqueue has no preStop
drain.

**Gate:** each fix has a test that fails without it and passes with it.
The quickstart survives a Postgres restart with no manual step.

### Phase 3: release pipeline (`release-plan.md`)

| ID | Task | Needs | Done when | Status | Owner | Files |
|---|---|---|---|---|---|---|
| T3.1 | CI job: install the chart on kind under the `restricted` Pod Security Standard; enqueue, verified delivery, upgrade with `--reset-then-reuse-values`, uninstall. Parked if D6-T holds | phase 2 | The CI job is green | todo | Sonnet | `.github/workflows/ci.yml` |
| T3.2 | `Chart.yaml` `version` and `appVersion` become 0.1.0, not 0.3.1 and `edge` (nothing was published); `CHANGELOG.md` with a 0.1.0 section | phase 1 | `rg edge deploy/helm/stafett-worker/Chart.yaml` finds nothing; `test -s CHANGELOG.md` | todo | Sonnet | `Chart.yaml`, `CHANGELOG.md` (new) |
| T3.3 | CI step: the versions in `worker/pyproject.toml`, `stafett_worker.__version__`, and `Chart.yaml` (`version`, `appVersion`) agree | T3.2 | The step's command fails on a planted mismatch and passes without it | todo | Sonnet | `.github/workflows/ci.yml` |
| T3.4 | Dependabot or Renovate for base images, `uv.lock`, and Actions. Parked if D6-T holds | D1 | First update PR opens | todo | Sonnet | `.github/dependabot.yml` (new) |
| T3.5 | Base images pinned by digest; `USER 10001`, not `USER app` | T1.13 | `rg -c '@sha256:' deploy/Dockerfile` prints 2 | todo | Sonnet | `deploy/Dockerfile` |
| T3.6 | CI runs the image with `--read-only --cap-drop ALL` in its smoke steps | T3.5, T3.3 | CI's image job is green | todo | Sonnet | `.github/workflows/ci.yml` |
| T3.7 | Release workflow draft. On a `v*` tag: check the versions against the tag; build `linux/amd64` and `linux/arm64` with SBOM and provenance; push `ghcr.io/janbjorge/stafett:X.Y.Z` and `latest`; `helm push` to `oci://ghcr.io/janbjorge/charts`; draft a GitHub release from the CHANGELOG section | D1, T3.6 | jb reviewed the draft; `docker buildx build --platform linux/amd64,linux/arm64 -f deploy/Dockerfile .` builds | todo | Sonnet | `.github/workflows/release.yml` (new) |
| T3.8 | cosign signing and a Trivy gate in the release workflow. Parked if D6-T holds | T3.7 | jb reviewed the draft | todo | Sonnet | `.github/workflows/release.yml` |

**Gate:** jb approved the T3.7 draft. T3.1 is green, unless D6-T parked it.

### Phase 4: managed Postgres

| ID | Task | Needs | Done when | Status | Owner | Files |
|---|---|---|---|---|---|---|
| T4.1 | Run setup, enqueue, verified delivery, and a restart on each managed Postgres D4 names, over a direct connection | D4, phase 2 | One line per provider in `docs/deployment.md`: works, or the limit | todo | main session | |

### Phase 5: docs

Docs go to 4 pages (D6-S), one page per commit.

| ID | Task | Needs | Done when | Status | Owner | Files |
|---|---|---|---|---|---|---|
| T5.1 | `docs/reference.md` from `api-reference.md` and `configuration.md`; every link updated (D6-S) | phase 1, D6-S | `rg -l 'api-reference\.md\|configuration\.md' docs README.md deploy examples` finds nothing | todo | Sonnet | `docs/*.md`, `README.md`, chart `README.md` |
| T5.2 | `how-it-works.md`: retries, the delivery guarantee, and what Stafett stores go into `reference.md`; "The pieces" goes into `README.md`; the file is deleted | T5.1 | `rg -l 'how-it-works' docs README.md deploy` finds nothing | todo | Sonnet | `docs/*.md`, `README.md` |
| T5.3 | `troubleshooting.md` goes into `operations.md` | T5.2 | `rg -l 'troubleshooting\.md' docs README.md deploy` finds nothing | todo | Sonnet | `docs/*.md`, `README.md` |
| T5.4 | `when-not-to-use.md` becomes a README section | T5.3 | `rg --files docs` lists 4 files | todo | Sonnet | `docs/when-not-to-use.md`, `README.md`, `docs/*.md` |
| T5.5 | Docs say that `pgq requeue` fails while an active job holds the same dedupe key. The dead-job reason query is already in `docs/operations.md:50` | T5.3 | `rg -q 'requeue.*dedupe\|dedupe.*requeue' docs` passes | todo | Sonnet | `docs/operations.md` |
| T5.6 | Docs use the published coordinates. Today `docs/deployment.md:33` and the chart README install an image that is not published | T6.1 | `rg 'build:' examples/quickstart` finds nothing | todo | Sonnet | `examples/quickstart/docker-compose.yml`, `docs/*.md`, chart `README.md` |
| T5.7 | If D1 is public: `SECURITY.md` that points to GitHub's private vulnerability reporting | D1 | `test -s SECURITY.md` | todo | Sonnet | `SECURITY.md` (new) |

**Gate:** `docs/getting-started.md` runs as written against the published
image (T6.2).

### Phase 6: launch

Every step here is visible outside. jb approves each one.

| ID | Task | Needs | Done when | Status | Owner | Files |
|---|---|---|---|---|---|---|
| T6.1 | Tag `v0.1.0`; publish the image and the chart; set the ghcr packages public | phase 2, phase 3, D7 | `docker pull` of the published image works without login | todo | jb | |
| T6.2 | Install from the published artifacts on a clean machine: Compose and kind | T6.1 | Verified delivery on both | todo | main session | |
| T6.3 | List the chart on Artifact Hub. Parked if D6-T holds | T6.1 | The listing is live | todo | jb | |
| T6.4 | Announcement drafts: pgqueuer README and docs, Show HN, r/PostgreSQL, r/selfhosted | T6.2 | jb posted them | todo | main session drafts, jb posts | |

**Gate:** T6.2 passes.

### Phase 7: validation (90 days from T6.4)

| ID | Task | Needs | Done when | Status | Owner | Files |
|---|---|---|---|---|---|---|
| T7.1 | Add one row a week to section 6 | T6.4, D2 | 13 rows | todo | main session | |
| T7.2 | Go or kill | T7.1, D8 | Decision written in section 2 | todo | jb | |

### Parked until a go in T7.2

Opt-in API authentication (ADR 0004). SQL enqueue. Dashboard and portal
accounts. License keys, usage reporting, billing. `pgq web` in the image
(needs pgqueuer's `web` extra). Anything cut in phase 1 that users ask for.
D7 may move three of these into launch.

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
| Helm chart and its drift check | `deploy/helm/stafett-worker/`, `deploy/helm/check_manifest.py` |
| Plain Kubernetes manifest | `examples/kubernetes/stafett-worker.yaml` |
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
| 2026-12-03 | Portal and site deleted (T1.1): 85 files removed, both images still build | not committed |

## 10. Session log

| Date | Session did | Left open |
|---|---|---|
| 2026-12-03 | Read notes, ADR 0001, git log, issues, and rekal after four quiet weeks. Rewrote this file as the master plan. Code audit: worker read in full, deploy and portal by two Opus agents, main findings re-checked; cut list D6 and phases 1 and 2 written from it. jb: the portal dies; T1.1 done, not committed. Market review by a sub-agent, written up as D7 and D8. `notes/progress.py` adopted from lazyFPL; readiness now comes from "Needs". Tasks split into one-commit Sonnet rows with a "Files" column | D1 to D5, D6 B to V, D7, D8, Fly and Logfire cleanup |
