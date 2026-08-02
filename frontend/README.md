Dashboard.

Must ship in v1: DLQ inspection, requeue/replay, and per-endpoint delivery
logs with full request/response bodies.

Open decision: adapt pgqueuer's existing FastAPI+htmx dashboard (fast, one
deployable) or build a separate SPA (cleaner, another build step).
River ships `riverui` as a separate embeddable module — worth copying.
