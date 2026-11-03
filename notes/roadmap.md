# Stafett roadmap

**Status:** pivoting from the hosted HTTP relay to a self-hosted worker on the
customer's own Postgres (2026-10-24). The hosted build is frozen at commit
`a576927`; read its phases, old ADRs 0001-0049, and old notes there with
`git show a576927:<path>`.

**Plan:** `self-host-mvp-plan.md` (what and why), `self-host-model.md` (the
model), `self-host-epics.md` (epics E0-E8 with actions and done criteria).
The epics carry the work; this file carries state.

---

## Session handoff

Rolling state for whoever (human or agent) picks this up next. Update this
section at the end of a working session; keep it short and factual.

**Last updated:** 2026-10-26

**Just landed (2026-10-24):**
- Pivot notes: the model, the MVP plan, and the epics.
- pgqueuer pinned to 1.6 (`backend/pyproject.toml`). The vendored half of
  `backend/migrations/0001_schema.sql` is regenerated from 1.6; the 1.3 DDL
  lacked the `slot` column and failed the Postgres tests.
- ADR reset: old ADRs 0001-0049 deleted, replaced by a fresh 0001-0009, which carry
  only the rules that survive the pivot. `decisions/README.md` maps old
**Docs navigation (2026-11-03):** the public header now has one Docs entry
point. Individual documentation links live in a desktop sidebar that collapses
to a compact mobile navigation row.

  numbers to new ones. Hosted-era notes deleted, including the data
  model, GDPR, legal drafts, product brief, and pricing model (recoverable
  at `a576927`). E1 and E7 write fresh ones where needed.

**Not done from E0:**
- `hosted-final` tag: not created. The user declined it for now; `a576927`
  is the recovery point.
- License: Apache-2.0 is the proposal in ADR 0001; `LICENSE` is unchanged
  and #14 is open.
- Issue triage (table at the end of `self-host-epics.md`): not started.
  Draft first, apply after approval.

**Direction fix (2026-10-24):** enqueue is HTTP, not SQL. The customer's
container serves `POST /enqueue` on their own Postgres and answers `202`
only after the commit. No auth in the MVP; opt-in auth later. Stafett ships
no SQL functions, views, or roles: replay, cancel, and monitoring are
pgqueuer's `pgq` tools. ADR 0001 and 0004 (renamed), the model, the plan,
and epics E1, E2, E4, ES, E6, E7 are rewritten to match.

**Schema install (2026-10-24):** no vendored SQL and no Stafett migration
runner. `pgq upgrade` with `PGQUEUER_SCHEMA=stafett` installs and upgrades
the data plane; the Helm chart runs it as a hook Job (ADR 0004). E1's tests
are in `backend/tests/dataplane/`. Found on the way: the orjson jsonb codec
on Stafett's connections double-encodes pgqueuer's `headers` (E1 notes, fix
in E2).

**E2 started (2026-10-24):** `worker/` package, one image with two roles
(`STAFETT_ROLE=api|worker`, no default). Unit tests only; the Postgres API
tests and the end-to-end test are not written, and `worker/` is not in
pre-commit or CI yet.

**Portal schema (2026-10-24):** E4 cut pulled forward so
`backend/migrations/0001_schema.sql` matches the model: accounts, login
tokens, auth attempts, `stafett_license_keys`, `stafett_usage_buckets`.
`TenantId` is `CustomerId` (`cus_…`). The new tables have no code yet (E5).
Site copy and `docs/` still describe the hosted product (E7).

**Fly (2026-10-24):** `deploy/fly.toml` and the CI deploy job are gone, so a
push deploys nothing. The Fly app keeps running its last deploy until someone
stops it.

**E1 (2026-10-24):** all actions done. The codec finding is closed: the
portal's orjson `json`/`jsonb` codec is removed (no portal JSON columns),
and ADR 0007 rule 13 now forbids one. CI passed on `ded23a1`; gate ticked.

**E2 (2026-10-24):** done, gate ticked at `5566d8f`. Transaction poolers
are out of scope: `DATABASE_URL` must be a direct connection.

**E3 (2026-10-25):** done, gate ticked at `3359b53`. Two decisions:
`stafett-worker setup` creates Stafett's tables after pgqueuer's upgrade
(ADR 0004 rule 10), and both roles need a valid key. No production signing
key exists yet, so `stafett_worker/keys/` is empty and no real key verifies
until E5 makes one (deferred, decided 2026-10-25).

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

**License keys dropped (2026-10-25):** the user's call, "lets drop the key,
major todo". The worker's key gate, usage meter, heartbeat, and report loop
are removed, as are the portal's key and usage tables. ADR 0002 is marked
deferred; the restore list is "Deferred: license keys and usage" in the
epics. E5 is rescoped to register and onboard. `stafett-worker setup` stays.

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

**Next action:** E6: the managed Postgres matrix (Supabase, Neon, RDS),
which needs accounts the user creates, and the portal deploy job (#12).
Portal leftover: `STAFETT_API_BASE_URL` (`portal/src/stafett/config.py`)
only served the removed usage report.


**Open:** `notes/` holds pricing and competitive analysis. The repo is
private, so nothing to do now; decide before it is ever made public.

---

## MVP gates

The epics' "Done when" lines are the gates. Tick an epic here when its done
criteria hold, with the date and the commit.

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

Go/kill numbers from `self-host-mvp-plan.md` ("Validation gate"). E8 writes
the measured values here.
