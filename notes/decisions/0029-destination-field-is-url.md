# 0029: Destination field is `url`, not `callback_url`

**Status:** accepted (2026-08-05)

## Context

The public enqueue/schedule contract named the destination `callback_url`, and
marketing copy said "we call your URL back." That frames Stafett as a relay into
the caller's own webhook handler. The product is broader: give Stafett a job and
an HTTPS destination — your app, or a third-party API (Shopify, Slack, Resend,
and so on) — and Stafett pushes the payload there with retries, signing, and a
dead-letter queue.

`callback_url` was the wrong noun for that story. ADR 0028 already treated the
field as destination/content, not queue policy.

## Decision

- Rename the public JSON field `callback_url` → `url` on `POST /enqueue`,
  `POST /schedules`, and `ScheduleResponse`.
- Use the same name in domain models, persistence (`stafett_jobs.url`,
  `stafett_schedules.url`), and the control-plane schedule form.
- Lead public copy with destination delivery ("give us a job, we push it to the
  endpoint you want"), not "callback to your service."
- Standard Webhooks signing remains on every delivery. Destinations that do not
  verify it ignore the headers; destinations that do can keep using them.
  Auth for third-party APIs stays in the caller-supplied `headers`.

Breaking change while pre-alpha: no dual-read of `callback_url`. Requests that
still send `callback_url` get `422` (`extra="forbid"`).

## Consequences

- Destination columns are `url` in `backend/migrations/0001_schema.sql`
  (pre-alpha: single editable schema file, not a migration log).
- Docs, landing, OpenAPI examples, and AGENTS.md follow the `url` name.
- When HTTP method support lands, it sits beside `url` (or under a small
  destination object) — not inside `queue` (ADR 0028).
