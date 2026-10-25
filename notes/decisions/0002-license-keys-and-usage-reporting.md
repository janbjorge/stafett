# 0002: License keys and usage reporting

**Status:** deferred (2026-10-25). Accepted 2026-10-24 and built in E3
(`3359b53`), then removed from the MVP on the user's call: "lets drop the
key, major todo". The worker starts without a key and reports nothing; the
portal has no key or usage tables. This ADR stays as the design to restore.
The tracking item is "Deferred: license keys and usage" in
`notes/self-host-epics.md`.

**Replaces (old numbering):** ADR 0039 (usage meter and the enqueue billing gate), the meter
part only. The enqueue gate is dropped. Read it at `a576927`.

## Context

ADR 0001 moves delivery onto the customer's infrastructure. The business
model stays metered (`PriceBook` in `domain/billing.py`; the cost model is at `a576927`), so the worker has to tell
us what it did, and we have to know which customer it belongs to. This ADR
is the contract between the worker (epic E3) and the portal (epic E5),
tight enough that each side can be built against it separately.

Details and volumes are in `notes/self-host-model.md`, sections "License
key" and "Usage buckets".

## Decision

### License key

1. **Every tier needs a key,** the free tier included. Customers register
   at stafett.dev and issue keys in the portal.
2. **Format: JWT signed with EdDSA (Ed25519),** issued and verified with
   PyJWT. Written as `stk_<jwt>` so leaked-credential scanners can match
   it; the verifier strips the prefix.
3. **Verification is pinned.** Every decode passes `algorithms=["EdDSA"]`,
   the expected `issuer` and `audience`, and requires `iss`, `aud`, `sub`,
   `jti`, `iat`. The `alg` header never selects a key or an algorithm.
   Tests reject `alg: none`, HS256 signed with the public key, and an
   unknown `kid`.
4. **Claims are registered claims only:** `iss` = `https://stafett.dev`,
   `aud` = `stafett-worker`, `sub` = customer id, `jti` = license key id,
   `iat`. No plan claim: the plan can change while the key stays.
5. **No expiry.** An expiring key turns a routine restart into an outage.
   Revocation happens at the portal: the report endpoint rejects a revoked
   key, and the worker logs that loudly and keeps delivering.
6. **Verified offline** against public keys shipped in the image, selected
   by `kid`. Rotating our signing key means a new image that trusts both.
7. **Startup is the only gate.** Absent key, bad signature, or unknown
   `kid`: exit 1 with "get a key at https://stafett.dev". A valid key: start
   and log the key id, never the key.
8. **Shown once.** The portal stores key metadata, never the key.

### Usage reporting

9. **The 5-minute bucket is the only stored unit.**
   `bucket_start = date_bin('5 minutes', attempt_finished_at, '2000-01-01 00:00:00+00')`,
   UTC. Hours, days, and months are aggregates at query time.
10. **Counters per bucket:** `attempts`, `delivered`, `retried`, `dead`,
    `delivered_bytes`. Enqueue is not counted in the MVP; attempts are what
    a price would apply to.

11. **Meter semantics carried from old ADR 0039.** Metered per attempt, in the
    worker, outside the engine's transaction. Retries count.
    `delivered_bytes` is the body the transport sent (`CallbackResult`).
    A worker killed mid-attempt undercounts. That is the right direction of
    error: we never overstate what is owed.
12. **Worker side: `stafett.usage`,** one row per bucket with activity,
    `bucket_start` primary key. The in-process counter flushes every 10 s
    with an additive upsert; replicas add to the same rows. Reported buckets
    older than 7 days are deleted; unreported ones are kept.
13. **Report: `POST https://api.stafett.dev/v1/usage`,** bearer key, every
    5 minutes in the background. Body: up to 288 changed buckets, oldest
    first, plus `worker_version`, `postgres_version`, and `replicas`, a
    count per role (`{"api": n, "worker": m}`, from heartbeats seen in the
    last minute). Only `worker` pods report, one per cycle under an
    advisory lock. The key id comes from the token, never from the body.
14. **Responses:** 2xx accepted, set `reported_at`; 401 unknown or revoked
    key, log an error each cycle and keep delivering; 422 bad body; 429 and
    5xx retry next cycle. A network error retries next cycle.
15. **At-least-once and idempotent.** Each bucket is a running total. The
    portal upserts on `UNIQUE (license_id, bucket_start)` and keeps
    `GREATEST` per counter, so a resend or a stale lower total never lowers
    a count.
16. **Portal side: `stafett_usage_buckets`,** identity primary key,
    `customer_id NOT NULL` copied from the verified key's row, never from
    the request. Every per-customer query filters on `customer_id`. 5-minute
    rows are kept 90 days; no rollup tables until queries get slow.

## Consequences

- One public image, no private registry, no registry credentials.
- `pyjwt[crypto]` is a new dependency. No hand-rolled token format.
- Enforcement of the free allowance is honor-based: warnings, emails, and
  `past_due`, never a refusal (ADR 0001 invariant 3). It ships with billing
  (ADR 0009).
- A quiet install writes no usage rows and reports nothing but versions.
- The P0 option in the epics (Polar as the portal) would replace the offline
  JWT with an online key check. That reverses rules 2 to 7 and needs its own
  ADR if chosen.
