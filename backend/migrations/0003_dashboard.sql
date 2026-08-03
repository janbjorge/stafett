-- Control-plane support: freshness tracking, replay-safe attempt numbering,
-- LISTEN/NOTIFY change feed, and the read indexes the dashboard needs.
--
-- install_jobs_schema() replays every migration on each startup, so every
-- statement here has to be idempotent.

-- The jobs ledger sorts and displays an "Updated" column. This cannot be
-- derived from stafett_delivery_attempts: a queued job has no attempts yet.
ALTER TABLE stafett_jobs
    ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ;

UPDATE stafett_jobs
SET updated_at = created_at
WHERE updated_at IS NULL;

ALTER TABLE stafett_jobs
    ALTER COLUMN updated_at SET DEFAULT now();

ALTER TABLE stafett_jobs
    ALTER COLUMN updated_at SET NOT NULL;

-- Replaying a dead job creates a *new* pgqueuer entry whose attempt counter
-- restarts at 1. stafett_delivery_attempts is UNIQUE (job_id, attempt) and
-- upserts on conflict, so without an offset a replay would silently overwrite
-- the original attempt history. The worker adds this offset to the engine's
-- attempt number to keep numbering monotonic across replays.
ALTER TABLE stafett_jobs
    ADD COLUMN IF NOT EXISTS attempt_offset INTEGER NOT NULL DEFAULT 0
        CONSTRAINT stafett_jobs_attempt_offset_check CHECK (attempt_offset >= 0);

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

-- Change feed for the dashboard's SSE stream.
--
-- The API and the delivery worker are separate processes, so an in-process
-- event bus would never see worker-side status transitions. Emitting from the
-- database means every writer is covered no matter which process it runs in.
--
-- The payload carries identifiers and status only. Never add payload bodies,
-- callback URLs, or headers here: NOTIFY payloads are capped at 8000 bytes and
-- this data must not be logged or leaked.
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

-- Read paths: status filter chips and counts, ledger ordering, DLQ listing.
CREATE INDEX IF NOT EXISTS stafett_jobs_tenant_status_idx
    ON stafett_jobs (tenant_id, status);

CREATE INDEX IF NOT EXISTS stafett_jobs_tenant_updated_idx
    ON stafett_jobs (tenant_id, updated_at DESC);

-- Delivery log lookups: newest-attempt-first per job, and the throughput and
-- endpoint-health aggregates that scan a recent time window.
CREATE INDEX IF NOT EXISTS stafett_delivery_attempts_job_attempt_idx
    ON stafett_delivery_attempts (job_id, attempt DESC);

CREATE INDEX IF NOT EXISTS stafett_delivery_attempts_created_idx
    ON stafett_delivery_attempts (created_at DESC);
