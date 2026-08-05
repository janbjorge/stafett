-- Rename destination column: public API field is `url` (ADR 0029).
ALTER TABLE stafett_jobs RENAME COLUMN callback_url TO url;
ALTER TABLE stafett_schedules RENAME COLUMN callback_url TO url;
