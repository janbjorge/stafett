# 0026: Source is proprietary, not MIT

**Status:** accepted (2026-08-03)

## Context

The early strategy framed Stafett as open-core: an MIT-licensed queue with an
optional paid dashboard or Pro tier layered on top. That framing is written into
the strategy notes (`notes/pgqueuer-strategy-dossier.md`,
`notes/stafett-vs-brokers.md`, `notes/stafett-product-brief.md`) and into ADR
0017, which locks the rule "never gate the open-source queue; core MIT
library/API stays ungated".

ADR 0024 already moved the product thesis to a hosted relay that customers pay
Stafett to operate, and said self-hosting is secondary. An MIT core is
incompatible with that: MIT lets anyone run, copy, modify, and resell the exact
service we intend to sell. The empty `LICENSE` file and the `license_info={"name":
"MIT"}` in the FastAPI metadata were leftovers from the open-core framing and
would have published a licence we do not want to grant.

## Decision

**The Stafett source is proprietary and confidential. All rights reserved. It
is not open source, it will never be open-sourced, and it carries no MIT (or
other permissive) grant.**

- The Software is treated as a confidential trade secret, not published for
  public use. Any copy held by someone the copyright holder did not authorize
  was obtained improperly and is stolen; there is no "reference only" reading
  right.
- `LICENSE` is a proprietary, all-rights-reserved notice: possessing or reading
  the source grants no licence, and use, copying, modification, and distribution
  require written permission. Vendored third-party components (htmx, Swagger UI,
  and the dependency tree) keep their own licences; this notice covers only
  original Stafett code.
- The public OpenAPI metadata advertises `Proprietary - All rights reserved`,
  not MIT. The schema is public, so it states the licence rather than granting
  one.
- This supersedes the "core stays MIT" conclusion in ADR 0017 (item 5) and the
  open-core licensing lines in the strategy notes. The *shape* of the paid model
  in ADR 0017 (hosted checkout, entitlement, never gate a customer's dedicated
  deploy) is unaffected; only the licence of the code changes.

## Consequences

- We can operate the hosted relay without a permissive licence letting a third
  party stand up an identical competitor from our own code.
- Stafett cannot be marketed as open source or MIT. The strategy notes that
  still say "MIT" are historical research and are superseded here rather than
  rewritten in place; do not cite them for the licence.
- Contributions from outside would need a contributor agreement before we
  accept them, since there is no inbound open-source licence. Not a concern
  while the project is solo and pre-alpha, but worth stating.
- If a deliberate open-source or source-available relicence is ever wanted (for
  example a client SDK under a permissive licence while the server stays
  proprietary), it needs its own ADR and applies only to the named subtree.
- The copyright holder line in `LICENSE` is a placeholder ("Stafett") pending a
  real legal entity or personal name; refine before any public or commercial
  deploy.
