# 0025: Self-Hosted OpenAPI Explorer and Asset Caching

**Status:** accepted (2026-08-03)

## Context

The interactive API explorer lives at `/api-docs` (ADR 0018 moved it off `/docs`,
which serves prose). It was left to FastAPI's built-in Swagger page. That page
loads `swagger-ui.css` and `swagger-ui-bundle.js` from `cdn.jsdelivr.net`,
inlines its `SwaggerUIBundle({...})` boot call, and points a favicon at
`fastapi.tiangolo.com`. The dashboard CSP is `default-src 'self'` with
`script-src 'self'` and `style-src 'self' https://fonts.googleapis.com` (ADR
0018, widened only for the Inter font in ADR 0023). Every one of those three
fetches and the inline script is refused, so the browser rendered an empty
`<div id="swagger-ui">`. The page looked broken in production.

Fixing this exposed two latent caching bugs that had the same shape: an asset or
page cached by a browser did not update when we shipped a new one.

- Static URLs were stamped `?v=<package version>` and served
  `Cache-Control: immutable, max-age=1y`. The package version is bumped by hand
  and sat still across deploys, so an edited `site.css` stayed frozen in every
  browser that had already loaded it. The immutable promise was a lie.
- Rendered HTML carried no `Cache-Control` unless a route added `no-store` by
  hand. The explorer route forgot to, so browsers held the pre-fix HTML and kept
  reporting the old CSP violations after the fix deployed.

htmx also injects a `<style>` block for its indicator classes on load, which
`style-src 'self'` refuses; `site.css` already carries those exact rules.

## Decision

**Serve the explorer ourselves and keep the CSP strict.**

- Vendor `swagger-ui-dist` 5.29.0 (`swagger-ui.css` + `swagger-ui-bundle.js`)
  under `adapters/web/static/vendor/`, the same rule htmx follows in ADR 0018.
- `templates/api_docs.html` references those vendored assets; the boot call
  lives in `static/api-docs.js`, so no inline script. A `/api-docs` route in
  `adapters/web/routes.py` renders it.
- `docs_url=None` on the FastAPI app so the built-in page never shadows ours.
  The raw schema stays at `/openapi.json`. `/health` is dropped from the schema
  with `include_in_schema=False`.
- The standalone Swagger preset is left out (it only adds the topbar with a
  load-any-spec URL box) and so is FastAPI's off-origin favicon.

**Make the caching promises honest.**

- Static asset URLs carry `?v=<sha256 of the file contents, 12 hex>`, computed
  once at import in `templating.asset_url`. The URL changes exactly when the
  bytes do, so `immutable, max-age=1y` is safe and a deploy that edits an asset
  reaches every browser.
- Rendered HTML defaults to `Cache-Control: no-store`, set in
  `SecurityHeadersMiddleware` for every non-static response. A route that needs
  a different policy sets its own header, which wins. `no_store()` stays on the
  authenticated pages as a requirement rather than a default.

**Stop htmx injecting style.** `base.html` sets
`<meta name="htmx-config" content='{"includeIndicatorStyles":false}'>`; the
indicator rules already live in `site.css`.

## Consequences

- The explorer renders under the unchanged CSP. No CDN, no inline script, no
  off-origin favicon. `test_openapi_explorer_is_served_without_a_cdn_or_inline_script`
  and the `no-inline-style-or-script` parametrization pin that boundary.
- Editing any static asset busts its own cache without a manual version bump.
  `test_asset_urls_are_content_addressed_not_version_stamped` asserts the digest
  tracks file contents.
- HTML is never cached across a deploy, so stale markup can no longer point at
  assets that have moved. `test_rendered_pages_are_never_cached` covers it.
- The vendored bundle is ~1.5 MB. It is served with the far-future immutable
  cache like any other asset, so it is fetched once per content hash.
- Do not re-enable `docs_url`: FastAPI's page will silently break again under
  the CSP. The explorer is a first-party page now.
- Upgrading Swagger UI means re-vendoring both files; the content hash changes
  the URL automatically.
