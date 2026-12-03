# Architecture decision records

Numbered and append-only: supersede an ADR with a new one, never rewrite it.

Numbering restarted at 0001 on 2026-10-24 with the self-hosted pivot. The
hosted relay's ADRs (old 0001-0049) were deleted and their surviving rules
merged into the set below. Read an old one with
`git show a576927:notes/decisions/<file>`. Inside these ADRs, an old number
is always written "old ADR 00xx"; the old-number table is at
`git show 20df7f4:notes/decisions/README.md`.

## Active

| ADR | Decision |
|---|---|
| [0001](0001-self-hosted-on-the-customers-postgres.md) | Self-hosted on the customer's Postgres |
| [0003](0003-delivery-contract.md) | Delivery contract |
| [0004](0004-pgqueuer-owns-queue-state-and-the-http-contract.md) | pgqueuer owns queue state, and the HTTP API is the contract |
| [0005](0005-header-safety.md) | Header control |
| [0006](0006-postgres-hygiene.md) | Postgres hygiene: the wiki list, single-column keys, Postgres's clock (superseded 2026-12-03) |
| [0007](0007-code-architecture-and-libraries.md) | Code architecture and libraries |
| [0008](0008-portal-web-and-auth.md) | Portal web, authentication, and telemetry (superseded 2026-12-03: the portal is deleted) |
