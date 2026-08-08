# 0011: Layered Request Size Limits

**Status:** accepted (2026-08-03)

## Context

`POST /enqueue` accepts a caller-supplied payload, headers, and callback URL that
Stafett persists and later delivers. Without bounds, a single request can bloat
the shared Postgres row, the pgqueuer job, and the delivery POST, and an
oversized body consumes worker memory before any validation runs. FastAPI reads
and parses the whole body before a Pydantic validator sees it, so an app-level
check cannot be the only defense.

## Decision

Enforce size at **two layers**, each with a distinct job. Use binary units:
`1 MiB = 1_048_576 bytes`.

**App layer: the job-size contract (`EnqueueRequest`).**
- `payload`: **1 MiB** compact-JSON encoded (`orjson.dumps`, ADR 0015), rejected
  with `422`. This is the value we store and deliver.
- `callback_url`: max **2048** chars (`UrlConstraints(max_length=...)`).
- `headers`: max **50** entries; each value max **4096** bytes.
- Constants live in `adapters/api/schemas.py` (`MAX_PAYLOAD_BYTES`,
  `MAX_CALLBACK_URL_LENGTH`, `MAX_HEADER_COUNT`, `MAX_HEADER_VALUE_LENGTH`).

**Edge layer: the blunt shield (nginx / Fly, at deploy time).**
- Cap the **whole request body** at **2 MiB** and reject earlier with `413`,
  before it reaches gunicorn/uvicorn workers.
- Larger than the 1 MiB payload cap on purpose: the request also carries the URL,
  the headers map, and JSON framing, so the body is legitimately bigger than
  `payload` alone. The edge protects the process; the app enforces the contract.

## Fly / deploy reminder

**Update 2026-08-08:** Fly Proxy turned out to have no body-size knob, so the
2 MiB clip is enforced in application middleware instead
(`RequestSizeLimitMiddleware` in `adapters/web/security.py`, outermost on both
apps): a declared `Content-Length` over the cap is refused without reading
the body, and a chunked or lying body is counted mid-stream and cut off with
`413`. If an edge proxy with a body limit ever fronts the app, keep both.

Original plan below, kept for the record.

**This is not wired yet: apply it when `deploy/` is hardened (Phase 4).**
- Fly proxy / any nginx in front: set `client_max_body_size 2m;` (or the Fly
  equivalent). It cannot understand "payload field only," so keep semantic
  limits in Stafett and use the edge purely as a coarse byte clip.
- Keep the edge cap ≥ the app payload cap plus headroom for URL/headers/framing;
  if `MAX_PAYLOAD_BYTES` changes, revisit the 2 MiB edge value.

## Consequences

- Job size is bounded at the product boundary with clear `422` errors, and the
  process is shielded from oversized bodies with a coarse `413`.
- Two numbers to keep in sync (1 MiB app / 2 MiB edge); this ADR is the record so
  the edge cap is not forgotten at Fly setup.
- Streaming/large-object delivery stays out of scope, consistent with the frozen
  scope and anti-personas.
