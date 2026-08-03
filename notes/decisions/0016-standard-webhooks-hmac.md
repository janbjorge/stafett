# 0016 — Standard Webhooks HMAC Signing

**Status:** accepted (2026-08-03)

## Context

Outbound callbacks must be authenticatable. AGENTS.md forbids inventing a
custom HMAC scheme. The industry convention is **Standard Webhooks**
(Svix et al.): `webhook-id` / `webhook-timestamp` / `webhook-signature`,
HMAC-SHA256 over `{id}.{timestamp}.{body}`, secrets prefixed `whsec_`.

Signing must cover the exact bytes on the wire. `httpx2`'s `json=` encoder is
not under our control and can diverge from orjson (ADR 0015).

## Decision

- Sign every delivery attempt with the official **`standardwebhooks`** library.
  No hand-rolled HMAC.
- Encode the request body with **orjson** in the HTTP adapter; sign those bytes;
  POST `content=` (not `json=`).
- `webhook-id` is the job UUID string — stable across retries (idempotency key).
- `webhook-timestamp` is per attempt (Unix seconds).
- Signing headers always override any customer-supplied `webhook-*` headers.
- `STAFETT_SIGNING_SECRET` is the shared secret (`whsec_…`).

Golden vectors from the Standard Webhooks Python tests lock the wire format.

## Consequences

- Consumers verify with any Standard Webhooks–compatible library.
- Body encode and signature stay in `adapters/http`; domain stays crypto-free.
- Changing body encoding later requires re-signing the new bytes — never sign a
  different serialization than the one sent.
