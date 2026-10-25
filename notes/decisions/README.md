# Architecture decision records

Numbered and append-only: supersede an ADR with a new one, never rewrite it.

Numbering restarted at 0001 on 2026-10-24 with the self-hosted pivot. The
hosted relay's ADRs (old 0001-0049) were deleted and their surviving rules
merged into the set below. Read an old one with
`git show a576927:notes/decisions/<file>`. Inside these ADRs, an old number
is always written "old ADR 00xx"; the table at the bottom maps each one to
its successor.

## Active

| ADR | Decision |
|---|---|
| [0001](0001-self-hosted-on-the-customers-postgres.md) | Self-hosted on the customer's Postgres |
| [0002](0002-license-keys-and-usage-reporting.md) | License keys and usage reporting (deferred 2026-10-25) |
| [0003](0003-delivery-contract.md) | Delivery contract |
| [0004](0004-pgqueuer-owns-queue-state-and-the-http-contract.md) | pgqueuer owns queue state, and the HTTP API is the contract |
| [0005](0005-header-safety.md) | Header safety |
| [0006](0006-postgres-hygiene.md) | Postgres hygiene: the wiki list, single-column keys, Postgres's clock |
| [0007](0007-code-architecture-and-libraries.md) | Code architecture and libraries |
| [0008](0008-portal-web-and-auth.md) | Portal web, authentication, and telemetry |
| [0009](0009-billing-deferred.md) | Billing is deferred to the paid version |

## Old numbers (hosted, at `a576927`)

| Old | Title | Now in |
|---|---|---|
| old 0001 | http server as separate repo | 0001 |
| old 0002 | name stafett | 0001 |
| old 0003 | queue backend port | 0007 |
| old 0004 | tenancy and hosting tiers | 0001 |
| old 0005 | inmemory backend scope | 0001 |
| old 0006 | queries and services | 0007 |
| old 0007 | hexagonal architecture | 0007 |
| old 0008 | newtype domain identifiers | 0007 |
| old 0009 | pgqueuer owns delivery loop | 0003 |
| old 0010 | context managers for resources | 0007 |
| old 0011 | request size limits | 0004 |
| old 0012 | delivery outcomes and retries | 0003 |
| old 0013 | testcontainers for postgres tests | 0007 |
| old 0014 | httpx2 for callback delivery | 0007 |
| old 0015 | orjson for json | 0007 |
| old 0016 | standard webhooks hmac | 0003 |
| old 0017 | hosted billing when needed | 0009 |
| old 0018 | server rendered control plane | 0008 |
| old 0019 | globals rich types no underscore attrs | 0007 |
| old 0020 | live updates via listen notify | 0008 |
| old 0021 | replay attempt numbering | 0003 |
| old 0022 | operator session and api tokens | 0008 |
| old 0023 | inter webfont from google fonts | 0008 |
| old 0024 | hosted relay is the product | 0001 |
| old 0025 | self hosted openapi explorer and asset caching | 0008 |
| old 0026 | source is proprietary not mit | 0001 |
| old 0027 | cron to http schedules | 0007 |
| old 0028 | enqueue queue options object | 0004 |
| old 0029 | destination field is url | 0004 |
| old 0030 | queue backend stays pgqueuer | 0004 |
| old 0031 | typically once delivery copy | 0003 |
| old 0032 | delivery hop counting | 0005 |
| old 0033 | shared postgres only | 0001 |
| old 0034 | delivery attribution headers | 0005 |
| old 0035 | tenant id is the delivery identifier | 0001 |
| old 0036 | pgqueuer owns queue state | 0004 |
| old 0037 | passwordless login and email provider | 0008 |
| old 0038 | postgres dont do this | 0006 |
| old 0039 | usage meter and enqueue billing gate | 0002 |
| old 0040 | no composite primary keys | 0006 |
| old 0041 | owasp cheat sheets are normative | 0008 |
| old 0042 | session lifetime and authentication rate limits | 0008 |
| old 0043 | postgres clock is authoritative | 0006 |
| old 0044 | observability via logfire | 0005, 0008 |
| old 0045 | remove cron schedules | 0007 |
| old 0046 | remove priority | 0007 |
| old 0047 | three origins and two services | 0008 |
| old 0048 | live regions do not animate | 0008 |
| old 0049 | polar is the billing provider | 0009 |
