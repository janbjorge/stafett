# Security policy

## Reporting a vulnerability

Use GitHub's private vulnerability reporting. Open this repository's Security
tab and choose "Report a vulnerability". Please do not open a public issue for
a vulnerability.

## Supported versions

Only the latest release gets fixes.

## Not a vulnerability

These are documented behaviour:

- The `enqueue` API has no authentication. Keep its port off the public
  internet.
- The `deliver` role POSTs to any URL a caller enqueues. Restrict where it can
  connect with an egress NetworkPolicy or a firewall.
- Delivery is at-least-once. Receivers dedupe on `webhook-id`.

## pgqueuer

pgqueuer is a separate project. Report a vulnerability in pgqueuer itself to
pgqueuer's own repository.
