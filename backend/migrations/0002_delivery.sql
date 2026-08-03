UPDATE stafett_jobs
SET status = 'dead'
WHERE status = 'failed';

ALTER TABLE stafett_jobs
    DROP CONSTRAINT IF EXISTS stafett_jobs_status_check;

ALTER TABLE stafett_jobs
    ADD CONSTRAINT stafett_jobs_status_check CHECK (
        status IN ('queued', 'delivering', 'delivered', 'retrying', 'dead')
    );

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
