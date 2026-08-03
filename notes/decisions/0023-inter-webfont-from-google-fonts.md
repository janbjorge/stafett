# 0023 — Inter Webfont from Google Fonts

**Status:** accepted (2026-08-03)

## Context

The approved dashboard design (`Token dashboard design directions/`) is typographic
— there is no iconography, no imagery, and no colour beyond status semantics. Its
hierarchy is carried almost entirely by weight and tracking in Inter: the
`STAFETT` wordmark at 850/-0.03em, page headings at 850 2.1rem/-0.04em, and the
overview's metric numbers at 850 3rem/-0.04em. The handoff calls out
`Inter (400/500/600/700/850)` explicitly and marks colour and type scale as
final-intent.

ADR 0018 chose to fetch nothing off-origin, so `site.css` declared
`Inter, system-ui, …` and relied on Inter being installed locally. It usually is
not. On a stock macOS the whole dashboard falls back to SF Pro, and because
`font-synthesis: none` is set, the 850 weight silently collapses to whatever bold
the fallback happens to carry. Tracking tuned for Inter's metrics then reads as
slightly wrong everywhere at once. The result was a dashboard that matched the
design in structure but not in appearance.

Three options were considered: self-host an Inter woff2 in `static/fonts/`, fetch
Inter from Google Fonts, or abandon Inter and retune weights and tracking for the
system face.

## Decision

**Fetch Inter from Google Fonts** and widen the CSP by exactly two origins.

- `base.html` loads `fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;850`
  with `display=swap`, preceded by `preconnect` to the stylesheet and file origins.
- `style-src 'self' https://fonts.googleapis.com` and
  `font-src 'self' https://fonts.gstatic.com`. These are named separately because
  the two directives do not inherit from one another, and neither origin gains
  `script-src` or `form-action`.
- `--font-sans` keeps a locally installed Inter ahead of the webfont and
  `system-ui` behind it, so a blocked or offline load degrades instead of breaking.
- Mono stays on the platform stack. The mock used JetBrains Mono for prototyping
  only, and the handoff asks production not to add a second face.

## Consequences

- The design renders as drawn on a machine without Inter installed, which is the
  common case.
- The dashboard now makes a third-party request on load. For a self-hosted
  operator console that is a real privacy and availability regression: the font
  origin sees operator IPs, and an air-gapped or firewalled deployment gets the
  fallback face. `display=swap` keeps text readable throughout, so the failure
  mode is cosmetic rather than a blank page.
- Two render-blocking requests to a new origin land on first paint. `preconnect`
  covers the handshake, and the font is cached across the whole session.
- This is the only off-origin fetch in the app. Everything executable stays
  vendored, so no CDN can inject script. `test_csp_allows_the_font_origins_and_nothing_else_third_party`
  pins that boundary, and `test_google_fonts_is_the_only_third_party_origin`
  asserts no other origin creeps into the markup.
- Supersedes the no-webfont consequence in ADR 0018.
- If the privacy or offline cost later outweighs the fidelity, self-hosting the
  OFL woff2 under `static/fonts/` restores `default-src 'self'` with no template
  change beyond the `@font-face` block.
