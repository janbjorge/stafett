# 0015 — orjson for JSON encode/decode

**Status:** accepted (2026-08-03)

## Context

Stafett stores and size-checks job payloads as JSON. The stdlib `json` module is
correct but slower and allocates more than necessary on every enqueue and every
row load. Payload size validation previously used `pydantic_core.to_json`, which
could disagree with whatever we later wrote to Postgres.

## Decision

Use **`orjson`** for every Stafett-owned `loads` / `dumps` of job JSON.

- asyncpg connections install orjson codecs for `json` / `jsonb` in
  `open_pool` / `open_connection`, so persistence reads and writes Python values
  while orjson owns the wire encode/decode.
- The enqueue payload size cap uses `len(orjson.dumps(value))` so the byte limit
  matches what the codec stores.
- Do **not** use the stdlib `json` module for these paths. Prefer `orjson` for any
  new encode/decode of job or attempt JSON as well.
- Domain stays free of JSON libraries; encode/decode stays in adapters.

httpx2's own `json=` request body encoding is out of scope here — we do not
monkey-patch the HTTP client. The ADR covers Stafett-owned serialization only.

## Consequences

- One encoder for size check and storage; no drift between "accepted" and "stored".
- `orjson` is stricter than stdlib (no `default=` fallback); enqueue payloads are
  already `JsonValue`, so that matches the API contract.
- `orjson` is a native extension wheel; keep it in the runtime image, not just
  dev deps.
- Key order and whitespace follow orjson defaults (compact, sorted keys off by
  default). Do not depend on exact byte equality of payloads across encoders.
