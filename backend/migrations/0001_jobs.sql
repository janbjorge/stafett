CREATE TABLE IF NOT EXISTS stafett_jobs (
    id UUID PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    callback_url TEXT NOT NULL,
    payload JSONB,
    headers JSONB NOT NULL DEFAULT '{}'::jsonb,
    status TEXT NOT NULL CHECK (
        status IN ('queued', 'delivering', 'delivered', 'failed', 'dead')
    ),
    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    created_at TIMESTAMPTZ NOT NULL,
    execute_after TIMESTAMPTZ NOT NULL
);

CREATE INDEX IF NOT EXISTS stafett_jobs_tenant_created_idx
    ON stafett_jobs (tenant_id, created_at DESC);
