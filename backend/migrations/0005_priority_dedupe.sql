-- Priority and client-supplied dedupe keys on Stafett-owned job state.
-- install_jobs_schema() replays every migration, so statements are idempotent.

ALTER TABLE stafett_jobs
    ADD COLUMN IF NOT EXISTS priority INTEGER NOT NULL DEFAULT 0;

ALTER TABLE stafett_jobs
    DROP CONSTRAINT IF EXISTS stafett_jobs_priority_check;

ALTER TABLE stafett_jobs
    ADD CONSTRAINT stafett_jobs_priority_check
        CHECK (priority BETWEEN -100 AND 100);

ALTER TABLE stafett_jobs
    ADD COLUMN IF NOT EXISTS dedupe_key TEXT;

-- Active uniqueness lives in pgqueuer's partial unique index. This index is
-- for operator lookups and dashboards only.
CREATE INDEX IF NOT EXISTS stafett_jobs_tenant_dedupe_idx
    ON stafett_jobs (tenant_id, dedupe_key)
    WHERE dedupe_key IS NOT NULL;
