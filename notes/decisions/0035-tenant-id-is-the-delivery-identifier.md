# 0035: The delivery identifier is the tenant id, which is minted opaque

**Status:** accepted (2026-08-09)
**Supersedes:** ADR 0034 §2 (the derived `stafett-tenant` fingerprint)

## Context

ADR 0034 gave every delivery a `stafett-tenant` header so a destination operator
could name the sender in an abuse report and block one account rather than all of
Stafett. The value was `HMAC-SHA256(signing_secret, "stafett-tenant-v1:" +
tenant_id)`, truncated to 8 bytes, because `TenantId` was a bare string we could
later fill with an email or a company name; publishing it verbatim would have
leaked whatever it became.

That reasoning protected the wrong end. It accepted an unconstrained identifier
and then hid it, which costs a derivation, a shared-secret domain, and a triage
step that recomputes digests to answer "who is this?". The header is also the
one thing in a delivery a destination can quote back at us, so it is worth
having it be the identifier we actually use.

## Decision

1. **`stafett-tenant` carries the tenant id verbatim.** No derivation, no shared
   secret, no recomputation to triage an abuse report.
2. **`TenantId` is minted, never chosen.** `ten_` plus 12 lowercase hex
   characters (`new_tenant_id`), so it cannot become an email address or a
   company name. `is_public_tenant_id` states the rule in one place, and the
   pre-alpha `DEFAULT_TENANT_ID` is shaped like a minted id so nothing
   downstream needs a special case.
3. **The human-facing name for an account stays separate** and stays inside. If
   a display name is ever added it is not this field, and it never ships in a
   header.

`TenantFingerprint` and its tests are deleted.

## Consequences

- What a destination sees is stable across jobs, retries, and replays, and still
  distinguishes tenants — the properties ADR 0034 wanted — without a one-way
  function in the path.
- An abuse report quoting `ten_9f2a1c8b4d70` is a direct lookup rather than a
  scan that recomputes a digest per candidate account.
- **The constraint moved into the type.** Anything that mints a `TenantId` must
  use `new_tenant_id`; taking a customer-supplied string would publish it to
  every destination that account points us at, silently and irreversibly.
  `tests/test_tenant_identity.py` is what holds that line.
- The signing secret is now used for one thing only (webhook signatures), so the
  domain-separation prefix that made sharing it acceptable is no longer needed.
- Everything else in ADR 0034 stands: the `User-Agent` with its `/abuse` contact
  URL, and the refusal to forward origin-describing headers.
