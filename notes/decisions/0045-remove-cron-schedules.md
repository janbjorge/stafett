# 0045: Remove cron schedules

**Status:** accepted (2026-08-14)
**Supersedes:** ADR 0027 (cron → HTTP schedules)

## Context

The 2026-08-14 modeling session established the landing page as the product
contract: a job is a delivery promise, and the whole product is four concepts
(promise, verdict, contract, ledger — see `notes/domain-model.md`). Cron
schedules appear nowhere on that page. They were a full vertical slice:
`domain/schedules/` with its own service, ports, and croniter dependency,
two repositories, a REST router, a control-plane page with presets, a schema
table, a pgqueuer minute ticker, and schedule cases in seven test files.

The codebase had grown past what its one developer could comfortably reason
about. An unadvertised subsystem of that size is complexity spent on a
promise nobody has been made.

## Decision

1. **Delete the slice.** `domain/schedules/`, `/schedules` API,
   `/app/schedules` UI, `stafett_schedules` table, the
   `stafett.tick_schedules` ticker, and the croniter dependency are gone.
   Pre-alpha schema policy applies: `0001_schema.sql` edited in place.
2. **Per-job delayed delivery stays.** `queue.delay_seconds` is on the
   homepage and is untouched. Only recurring standing orders were removed.
3. **pgqueuer-side cron stays, as infrastructure.** The vendored
   `pgqueuer_schedules` table and pgqueuer's `@schedule` facility remain
   available to adapters (for example future internal maintenance ticks),
   but they must never leak into the stafett domain. Enforcement is the
   existing architecture test: `tests/test_architecture.py` forbids
   `pgqueuer` imports anywhere under `domain/`.
4. **Revival path is git history plus ADR 0027.** If recurring delivery
   returns, it returns as a deliberately modeled concept (a standing order
   that mints promises), advertised on the page, not as a copy-paste of the
   deleted code.

## Consequences

- `domain/jobs` loses one consumer; the admission-control bypass for cron
  fires (and its test) disappears with the feature.
- ADR 0028's schedule examples, ADR 0029's schedule mentions, and ADR
  0043's anchor into `domain/schedules/service.py` now point at removed
  code. ADRs are immutable records; the anchors dangle and that is
  tolerated.
- `notes/gdpr.md` loses the `stafett_schedules` retention row — one less
  place customer payloads live indefinitely.
- The public API surface shrinks to enqueue, status (poll and stream),
  cancel, and the control plane.
