# 0014 — httpx2 for Callback Delivery

**Status:** accepted (2026-08-03)

## Context

Starlette 1.3 imports `httpx2` for its test client and only falls back to `httpx`
with a `StarletteDeprecationWarning`. `httpx2` is Pydantic's maintained fork of
`httpx 0.28.1` — the same public API under a new name, with `httpcore` forked to
`httpcore2`.

We had suppressed the warning in `pyproject.toml`, but the filter targeted
`DeprecationWarning` while `StarletteDeprecationWarning` subclasses
`UserWarning`, so it never matched and the warning printed on every run.

Keeping both clients was possible — `httpx2` for the test client, `httpx` for
delivery — but `httpx2.Client` and `httpx.Client` are distinct classes with
distinct exception hierarchies. Running the transport we test against and the
transport we ship on different packages invites subtle divergence in exactly the
path that matters most: outbound callback delivery.

## Decision

Use **`httpx2` everywhere**; drop `httpx` from the dependency tree.

- `HttpxCallbackClient` wraps `httpx2.AsyncClient` and catches `httpx2.HTTPError`.
- `worker_factory` builds the pooled client with `httpx2.Timeout`.
- Tests use `httpx2.MockTransport` and `httpx2` exception types.
- The import guard forbids both `httpx` and `httpx2` inside `domain/`, so a
  future reintroduction of either cannot leak into the core.
- We do **not** call `httpx2.alias_httpx()`. No dependency of ours still imports
  `httpx`, and process-wide aliasing is explicitly discouraged for anything but a
  migration crutch.

The obsolete warning filter is removed. `filterwarnings = ["error"]` replaces it,
so a warning of any category fails the suite instead of scrolling past — the
failure mode that hid this one.

## Consequences

- One HTTP client library across production and tests; the delivery path we test
  is the delivery path we ship.
- **TLS verification now uses the system trust store** (via `truststore`) rather
  than `certifi`. Callback delivery to customer HTTPS endpoints therefore honours
  OS-level CA configuration. Environments with a custom private CA should verify
  it is installed in the system store, or pass `verify=` explicitly.
- The outbound `User-Agent` is now `python-httpx2/<version>`. Any customer-side
  allowlist or log matcher keyed on `python-httpx/...` needs updating; call this
  out in delivery docs before customers depend on it.
- Log configuration keyed on the `httpx` / `httpcore.*` logger names must use
  `httpx2` / `httpcore2.*`.
- Warnings are now fatal in tests. An upstream deprecation can break CI on a
  dependency bump; the fix is to address it or add a scoped `filterwarnings`
  entry with a reason, not to disable the policy.
