-- Allow jobs that were cancelled before the first delivery attempt.
ALTER TABLE stafett_jobs
    DROP CONSTRAINT IF EXISTS stafett_jobs_status_check;

ALTER TABLE stafett_jobs
    ADD CONSTRAINT stafett_jobs_status_check CHECK (
        status IN (
            'queued',
            'delivering',
            'delivered',
            'retrying',
            'dead',
            'canceled'
        )
    );
