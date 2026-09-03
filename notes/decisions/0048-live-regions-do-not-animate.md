# 0048: Live regions do not animate, and polling is a backstop

**Status:** accepted (2026-09-03)

## Context

The control plane refreshes itself two ways at once. The SSE stream pushes
rendered HTML for the filter-independent regions (metrics, DLQ badge,
freshness), and it pushes a bare `jobs-changed` signal that the four
filter-dependent table bodies use to refetch their own fragment, because the
server does not know each client's status filter, search term, or page.

Every one of those four fragments carried `hx-swap="outerHTML transition:true"`
and `hx-trigger="sse:jobs-changed from:body, every 10s"`. Both halves cost more
than they were buying.

`transition:true` is htmx's hook into `document.startViewTransition`. The API is
document-scoped: it snapshots the old tree, forces a layout and a paint, snapshots
the new tree, and cross-fades between them, all on the main thread. The change
feed coalesces bursts into one push per 200ms (`COALESCE_SECONDS` in
`adapters/web/routes/jobs.py`), so a busy queue can drive five of those a second,
with three plain SSE swaps stacked on each. Overlapping transitions get skipped
by the browser, so the capture cost is paid for an animation that never renders.
The animation was also the wrong idea on its own terms: a view transition exists
to connect a before and an after for someone who caused the change, and nobody
causes an SSE push. The same reasoning already retired the cross-fade on
control-plane navigation.

The `every 10s` interval was written as the fallback for deployments with no
Postgres listener behind the feed (the in-memory dev app, which answers the SSE
endpoint with a 501). It was never conditional on that, so a dashboard with a
healthy feed spent four fragment requests, four server renders, and four DOM
swaps every ten seconds confirming that nothing had changed.

Background: ["The browser's main thread is
expensive"](https://kciter.so/posts/the-expensive-main-thread/en/) — the
batching and deferring arguments apply here. The article's other two strategies
do not: splitting long tasks and moving work to a Web Worker assume CPU-bound
JavaScript, and this dashboard has none. `app.js` is 4KB, pages hold 25 rows,
and the stylesheet has one transition in it.

## Decision

1. **A region that updates on its own never animates its swap.** No
   `transition:true` on anything driven by the change feed or by a poll.
   Transitions are for swaps an operator caused, and we are not currently
   using any. `tests/test_web.py::test_live_regions_never_animate_their_swap`
   holds the line.
2. **With the feed connected, the interval is a backstop, not the refresh.**
   `macros.live_trigger` renders `sse:jobs-changed from:body, every 60s` where a
   listener backs the feed and `every 10s` where none does. The slow interval
   stays because an SSE stream can die behind a proxy without the browser
   noticing; it is deliberately too slow to matter when the feed is healthy.
3. **A fragment renders its own trigger, so it is told about the feed.**
   `_fragment` takes the request and passes `url_for_events` exactly as
   `_render` does. Without it the first refetch would rewrite the trigger back
   to the 10s poll and the backstop would quietly become the refresh again.
   `tests/test_web.py::test_a_refetched_fragment_keeps_the_live_trigger` covers
   both halves.
4. **Timers idle when nobody is watching.** The freshness label's 1Hz tick
   returns early on `document.hidden` and writes `textContent` only when the
   string actually changed, catching up on `visibilitychange`. Past a minute
   the label changes once a minute, so almost every tick had been dirtying
   style for an identical string.

## Consequences

- Under a delivery burst the dashboard does strictly less main-thread work per
  push: one swap per table instead of a swap wrapped in a document transition.
  This is reasoning from what the View Transition API does, not a measurement —
  nobody has profiled the before and after.
- Table updates now appear instantly instead of fading in. That is the intended
  result, and it also removes an animation that ran regardless of
  `prefers-reduced-motion`, which nothing in the stylesheet or templates
  currently honours.
- A dashboard whose SSE stream dies silently can now sit up to 60 seconds stale
  instead of 10. Detecting a dead stream properly (`htmx:sseError`, or a
  heartbeat on the stream) would let the backstop go away entirely; until then
  the 60s interval is the cheap version.
- The 1.5MB vendored `swagger-ui-bundle.js` on `/api-docs` is still the largest
  single main-thread task in the product. It is deferred and immutably cached,
  it is a docs page, and the cost is paid once, so it is deliberately left
  alone. Revisit only if the explorer becomes a surface people use in anger.
