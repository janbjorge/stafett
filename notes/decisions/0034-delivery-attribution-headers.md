# 0034: Deliveries name Stafett, and never carry client-IP headers

**Status:** accepted (2026-08-08); §2 superseded by ADR 0035 (2026-08-09)

> **Amendment.** `stafett-tenant` no longer carries a derived fingerprint. It
> carries the tenant id itself, which is safe because ADR 0035 makes tenant ids
> minted and opaque rather than free-form. The rest of this ADR stands.

## Problem

Deliveries leave Stafett's IP addresses, signed with Stafett's key, at a
destination the enqueuing account chose. Two consequences had no answer in the
code:

1. **The destination cannot tell who sent it, or ask anyone to stop.** Attempts
   went out under httpx2's default `User-Agent` with nothing tying them to an
   account. The only lever a receiving operator had was blocking our whole
   address range, and an abuse report we could not map back to an account is
   one we cannot act on. Norwegian corporate liability turns partly on the
   preventive measures a foretak actually had (straffeloven § 28); an abuse
   channel nobody can find is not one of them.

2. **Callers could forge request origin.** ADR 0032 reserved `stafett-*` and
   `webhook-*`, so chain depth and signatures were safe. Everything else was
   forwarded verbatim, including `X-Forwarded-For`, `X-Real-IP`,
   `CF-Connecting-IP`, `True-Client-IP` and `Host`. Origins behind a trusted
   proxy parse those for rate limiting, geolocation, audit logs and IP
   allowlists, so we were handing every account a client-IP spoofing primitive
   aimed at third parties.

## Decision

1. **Every delivery carries `user-agent: Stafett/<version>
   (+https://stafett.dev/abuse)`.** The contact URL is the cheapest thing that
   turns "block the range" into "send us a report". `/abuse` is a public page,
   served by both the control-plane and site-only apps, giving the reporting
   address, how to recognise our traffic, what to include, and how to stop the
   traffic without waiting for us (any `4xx` except `429` ends the retries).
   A contact URL that 404s would be worse than none, so a test asserts the
   `User-Agent` and the route agree.
2. **Every delivery carries `stafett-tenant`,** the first 8 bytes of
   `HMAC-SHA256(signing_secret, "stafett-tenant-v1:" + tenant_id)` in hex. It is
   stable per account across jobs, retries and replays, so a destination can
   block one account instead of all of Stafett, and one-way, so we publish
   nothing about the account to arbitrary third parties. Triage recomputes and
   compares (`TenantFingerprint.matches`). The `stafett-tenant-v1:` prefix keeps
   this HMAC in a different message space from webhook signing, which is what
   makes reusing the signing secret acceptable; a derivation change bumps the
   suffix.
3. **Origin-describing headers are refused.** `x-forwarded-*` by prefix, plus
   `forwarded`, `x-real-ip`, `x-client-ip`, `x-originating-ip`,
   `x-cluster-client-ip`, `cf-connecting-ip`, `true-client-ip`,
   `fastly-client-ip`, `host` and `user-agent` by exact name. `422` at enqueue
   for `/enqueue` and `/schedules`, and stripped again at delivery so rows
   written before this ADR cannot drain out spoofed.
4. **Both rules live in `domain/jobs/headers.py`.** The API boundary and the
   HTTP adapter share one table; two copies would drift.

RFC 7239 semantics are the reason for (3), not just abuse: `Forwarded` and its
predecessors describe a request being proxied now, on behalf of a client that
is on the other end of the connection. A store-and-forward queue has no such
client — the enqueue may have happened hours earlier, or from a cron with no
HTTP client at all — so any value we put there would be fiction.

`host` is refused on its own merits (destination routing confusion, cache
poisoning). `user-agent` is refused rather than silently overridden: an
explicit `422` beats a header the caller believes it set.

## Limits of the guarantee

`stafett-tenant` identifies the *account*, not the person driving it. A stolen
API token attributes to the account it belongs to, which is correct for
suspension and wrong for blame.

Attribution is not prevention. It tells a victim who to name and lets us act on
a report; it does not stop the first burst. Destination ownership verification
is the control that would, and it is not in this ADR.

The digest is 8 bytes. That is not collision-proof in the cryptographic sense,
only in the operational one — it identifies an account among ours, and it is
not a signature.

Delivery-time stripping covers stored rows, but a header that is legitimate
today and dangerous tomorrow still needs the table updated in one place.

## Relation to earlier ADRs

- **0032** hop counting unchanged; `stafett-tenant` joins `stafett-hops` in the
  same reserved namespace, and `RESERVED_HEADER_PREFIXES` moves from the API
  schema module into the domain beside the new denylist.
- **0016** Standard Webhooks headers unchanged. The signing secret gains a
  second, domain-separated use.
- **0012** delivery outcomes unchanged.
- Nothing is superseded.
