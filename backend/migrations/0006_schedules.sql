-- Recurring cron → HTTP schedules (ADR 0027).
-- install_jobs_schema() replays every migration, so statements are idempotent.

CREATE TABLE IF NOT EXISTS stafett_schedules (
    id UUID PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    name TEXT NOT NULL,
    cron_expression TEXT NOT NULL,
    callback_url TEXT NOT NULL,
    payload JSONB,
    headers JSONB NOT NULL DEFAULT '{}'::jsonb,
    priority INTEGER NOT NULL DEFAULT 0
        CONSTRAINT stafett_schedules_priority_check CHECK (priority BETWEEN -100 AND 100),
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    next_run_at TIMESTAMPTZ NOT NULL,
    last_enqueued_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL
);

CREATE INDEX IF NOT EXISTS stafett_schedules_due_idx
    ON stafett_schedules (next_run_at)
    WHERE enabled;

CREATE INDEX IF NOT EXISTS stafett_schedules_tenant_idx
    ON stafett_schedules (tenant_id, created_at DESC);
