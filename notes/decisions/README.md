# Architecture decision records

Numbered and append-only: supersede an ADR with a new one, never rewrite it.

ADRs 0001-0049 were written for the hosted relay. They were deleted on
2026-10-24 and their surviving rules merged into 0050-0058. Read an old one
with `git show a576927:notes/decisions/<file>`; code comments that cite an
old number resolve through the table below.

## Active

| ADR | Decision |
|---|---|
| [0050](0050-self-hosted-on-the-customers-postgres.md) | Self-hosted on the customer's Postgres |
| [0051](0051-license-keys-and-usage-reporting.md) | License keys and usage reporting |
| [0052](0052-delivery-contract.md) | Delivery contract |
| [0053](0053-pgqueuer-owns-queue-state-and-the-sql-contract.md) | pgqueuer owns queue state, and the SQL contract is a public API |
| [0054](0054-header-safety.md) | Header safety |
| [0055](0055-postgres-hygiene.md) | Postgres hygiene: the wiki list, single-column keys, Postgres's clock |
| [0056](0056-code-architecture-and-libraries.md) | Code architecture and libraries |
| [0057](0057-portal-web-and-auth.md) | Portal web, authentication, and telemetry |
| [0058](0058-billing-deferred.md) | Billing is deferred to the paid version |

## Old numbers

| Old | Title at `a576927` | Now in |
|---|---|---|
| 0001 | http server as separate repo | 0050 |
| 0002 | name stafett | 0050 |
| 0003 | queue backend port | 0056 |
| 0004 | tenancy and hosting tiers | 0050 |
| 0005 | inmemory backend scope | 0050 |
| 0006 | queries and services | 0056 |
| 0007 | hexagonal architecture | 0056 |
| 0008 | newtype domain identifiers | 0056 |
| 0009 | pgqueuer owns delivery loop | 0052 |
| 0010 | context managers for resources | 0056 |
| 0011 | request size limits | 0053 |
| 0012 | delivery outcomes and retries | 0052 |
| 0013 | testcontainers for postgres tests | 0056 |
| 0014 | httpx2 for callback delivery | 0056 |
| 0015 | orjson for json | 0056 |
| 0016 | standard webhooks hmac | 0052 |
| 0017 | hosted billing when needed | 0058 |
| 0018 | server rendered control plane | 0057 |
| 0019 | globals rich types no underscore attrs | 0056 |
| 0020 | live updates via listen notify | 0057 |
| 0021 | replay attempt numbering | 0052 |
| 0022 | operator session and api tokens | 0057 |
| 0023 | inter webfont from google fonts | 0057 |
| 0024 | hosted relay is the product | 0050 |
| 0025 | self hosted openapi explorer and asset caching | 0057 |
| 0026 | source is proprietary not mit | 0050 |
| 0027 | cron to http schedules | 0056 |
| 0028 | enqueue queue options object | 0053 |
| 0029 | destination field is url | 0053 |
| 0030 | queue backend stays pgqueuer | 0053 |
| 0031 | typically once delivery copy | 0052 |
| 0032 | delivery hop counting | 0054 |
| 0033 | shared postgres only | 0050 |
| 0034 | delivery attribution headers | 0054 |
| 0035 | tenant id is the delivery identifier | 0050 |
| 0036 | pgqueuer owns queue state | 0053 |
| 0037 | passwordless login and email provider | 0057 |
| 0038 | postgres dont do this | 0055 |
| 0039 | usage meter and enqueue billing gate | 0051 |
| 0040 | no composite primary keys | 0055 |
| 0041 | owasp cheat sheets are normative | 0057 |
| 0042 | session lifetime and authentication rate limits | 0057 |
| 0043 | postgres clock is authoritative | 0055 |
| 0044 | observability via logfire | 0054, 0057 |
| 0045 | remove cron schedules | 0056 |
| 0046 | remove priority | 0056 |
| 0047 | three origins and two services | 0057 |
| 0048 | live regions do not animate | 0057 |
| 0049 | polar is the billing provider | 0058 |
