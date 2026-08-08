-- Stafett-owned schema (pre-alpha).
--
-- One file only: edit this in place. Do not append numbered migrations until
-- we leave pre-alpha. install_jobs_schema() applies every *.sql on startup;
-- statements here are idempotent for a fresh or already-applied DB. Schema
-- shape changes that ALTER cannot express cleanly → wipe the local DB and
-- re-apply.

-- Jobs ledger (public UUID / status / tenant / destination).
CREATE TABLE IF NOT EXISTS stafett_jobs (
    id UUID PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    url TEXT NOT NULL,
    payload JSONB,
    headers JSONB NOT NULL DEFAULT '{}'::jsonb,
    status TEXT NOT NULL CHECK (
        status IN (
            'queued',
            'delivering',
            'delivered',
            'retrying',
            'dead',
            'canceled'
        )
    ),
    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    priority INTEGER NOT NULL DEFAULT 0
        CONSTRAINT stafett_jobs_priority_check CHECK (priority BETWEEN -100 AND 100),
    dedupe_key TEXT,
    -- Replaying a dead job creates a new pgqueuer entry whose attempt counter
    -- restarts at 1. stafett_delivery_attempts is UNIQUE (job_id, attempt) and
    -- upserts on conflict, so the worker adds attempt_offset to keep numbering
    -- monotonic across replays.
    attempt_offset INTEGER NOT NULL DEFAULT 0
        CONSTRAINT stafett_jobs_attempt_offset_check CHECK (attempt_offset >= 0),
    -- Delivery chain depth (ADR 0032): 0 for jobs enqueued from outside
    -- Stafett, +1 for each enqueue made from inside a delivery handler.
    hop INTEGER NOT NULL DEFAULT 0
        CONSTRAINT stafett_jobs_hop_check CHECK (hop >= 0),
    created_at TIMESTAMPTZ NOT NULL,
    execute_after TIMESTAMPTZ NOT NULL,
    -- Ledger "Updated" column; cannot be derived from attempts (queued jobs
    -- have none yet).
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Idempotent catch-up for databases created before the column existed
-- (CREATE TABLE IF NOT EXISTS does not add columns to an existing table).
ALTER TABLE stafett_jobs
    ADD COLUMN IF NOT EXISTS hop INTEGER NOT NULL DEFAULT 0
        CONSTRAINT stafett_jobs_hop_check CHECK (hop >= 0);

CREATE INDEX IF NOT EXISTS stafett_jobs_tenant_created_idx
    ON stafett_jobs (tenant_id, created_at DESC);

CREATE INDEX IF NOT EXISTS stafett_jobs_tenant_status_idx
    ON stafett_jobs (tenant_id, status);

CREATE INDEX IF NOT EXISTS stafett_jobs_tenant_updated_idx
    ON stafett_jobs (tenant_id, updated_at DESC);

-- Active uniqueness lives in pgqueuer's partial unique index. This index is
-- for operator lookups and dashboards only.
CREATE INDEX IF NOT EXISTS stafett_jobs_tenant_dedupe_idx
    ON stafett_jobs (tenant_id, dedupe_key)
    WHERE dedupe_key IS NOT NULL;

CREATE OR REPLACE FUNCTION stafett_touch_updated_at()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    NEW.updated_at := now();
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS stafett_jobs_touch_updated_at ON stafett_jobs;
CREATE TRIGGER stafett_jobs_touch_updated_at
    BEFORE INSERT OR UPDATE ON stafett_jobs
    FOR EACH ROW
    EXECUTE FUNCTION stafett_touch_updated_at();

-- Change feed for dashboard / API SSE.
-- API and worker are separate processes, so an in-process bus would miss
-- worker-side transitions. Emitting from the DB covers every writer.
-- Payload: identifiers and status only. Never add bodies, destination URLs,
-- or headers — NOTIFY is capped at 8000 bytes and must not leak secrets.
CREATE OR REPLACE FUNCTION stafett_notify_job_change()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    PERFORM pg_notify(
        'stafett_jobs',
        json_build_object(
            'job_id', NEW.id,
            'tenant_id', NEW.tenant_id,
            'status', NEW.status
        )::text
    );
    RETURN NULL;
END;
$$;

DROP TRIGGER IF EXISTS stafett_jobs_notify ON stafett_jobs;
CREATE TRIGGER stafett_jobs_notify
    AFTER INSERT OR UPDATE OF status ON stafett_jobs
    FOR EACH ROW
    EXECUTE FUNCTION stafett_notify_job_change();

-- Per-attempt delivery ledger. UNIQUE (job_id, attempt) + upsert keeps
-- attempt numbers absolute across replays.
CREATE TABLE IF NOT EXISTS stafett_delivery_attempts (
    id BIGSERIAL PRIMARY KEY,
    job_id UUID NOT NULL REFERENCES stafett_jobs (id) ON DELETE CASCADE,
    attempt INTEGER NOT NULL CHECK (attempt >= 1),
    disposition TEXT NOT NULL CHECK (
        disposition IN ('delivered', 'retry', 'dead')
    ),
    status_code INTEGER,
    error TEXT,
    latency_ms INTEGER NOT NULL CHECK (latency_ms >= 0),
    response_snippet TEXT,
    created_at TIMESTAMPTZ NOT NULL,
    UNIQUE (job_id, attempt)
);

CREATE INDEX IF NOT EXISTS stafett_delivery_attempts_job_attempt_idx
    ON stafett_delivery_attempts (job_id, attempt DESC);

CREATE INDEX IF NOT EXISTS stafett_delivery_attempts_created_idx
    ON stafett_delivery_attempts (created_at DESC);

-- API tokens from the control plane. Only the SHA-256 digest is stored;
-- prefix is a masked fragment for the dashboard. Full secret shown once.
CREATE TABLE IF NOT EXISTS stafett_api_tokens (
    id UUID PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    name TEXT NOT NULL CHECK (char_length(name) BETWEEN 1 AND 80),
    prefix TEXT NOT NULL,
    digest BYTEA NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    revoked_at TIMESTAMPTZ,
    last_used_at TIMESTAMPTZ
);

CREATE UNIQUE INDEX IF NOT EXISTS stafett_api_tokens_digest_idx
    ON stafett_api_tokens (digest);

CREATE INDEX IF NOT EXISTS stafett_api_tokens_tenant_created_idx
    ON stafett_api_tokens (tenant_id, created_at DESC);

-- Recurring cron → HTTP schedules (ADR 0027).
CREATE TABLE IF NOT EXISTS stafett_schedules (
    id UUID PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    name TEXT NOT NULL,
    cron_expression TEXT NOT NULL,
    url TEXT NOT NULL,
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
