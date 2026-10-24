-- The portal's schema (stafett.dev): accounts, login links, auth attempts,
-- license keys, and the usage installs report. Pre-alpha: one file, applied
-- once. The model is notes/self-host-model.md, "Portal".
--
-- Customer installs never run this. Their data plane is pgqueuer's own
-- schema, installed and upgraded by `pgq upgrade` (ADR 0004).
--
-- Not idempotent (bare CREATE TABLE), so the runner in
-- adapters/persistence/schema.py applies it once and records it. Pre-alpha:
-- edit this file in place and wipe the local DB rather than appending a
-- numbered fix-up (see AGENTS.md).

-- Customer accounts (ADR 0008). One email owns exactly one customer; the row
-- is created only when a login link is redeemed, so an unverified address
-- never owns a customer. Email is stored already lower-cased by the domain, so the
-- unique index is on the column itself rather than an expression.
CREATE TABLE stafett_accounts (
    id UUID PRIMARY KEY,
    -- Stored already lower-cased by the domain (domain/email.normalize_email).
    -- The CHECK keeps that contract at the storage layer, so the unique index
    -- below cannot be defeated by a future call site that skips normalisation.
    email TEXT NOT NULL
        CONSTRAINT stafett_accounts_email_length_check
        CHECK (char_length(email) BETWEEN 3 AND 254)
        CONSTRAINT stafett_accounts_email_lowercase_check
        CHECK (email = lower(email)),
    customer_id TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    last_login_at TIMESTAMPTZ,
    -- Sessions issued at or before this instant are refused (ADR 0008). This
    -- one column is what makes a signed cookie revocable without a server-side
    -- session store: logging out stamps it, and the freshness middleware reads
    -- it on every authenticated request.
    sessions_valid_from TIMESTAMPTZ,
    -- Set by a self-service delete. The row (and its customer_id, and the
    -- usage keyed on that customer_id) is kept for 30 days rather than
    -- removed immediately: deleting it outright would let the same email sign
    -- up again straight away and land a fresh customer with a fresh free-plan
    -- allowance, which is exactly the loop a delete button must not offer. A
    -- non-null value blocks every login and sign-up for this email. The row
    -- is hard-deleted once 30 days pass (domain/accounts.py ACCOUNT_DELETE_RETENTION).
    deleted_at TIMESTAMPTZ
);

CREATE UNIQUE INDEX stafett_accounts_email_idx ON stafett_accounts (email);

CREATE UNIQUE INDEX stafett_accounts_customer_idx ON stafett_accounts (customer_id);

-- Serves the retention sweep (purge_deleted_before): partial, since almost
-- every row has a null deleted_at and a full index would just carry dead
-- weight for a column nothing else ever reads.
CREATE INDEX stafett_accounts_deleted_idx ON stafett_accounts (deleted_at)
    WHERE deleted_at IS NOT NULL;

-- Pending magic links. Only the SHA-256 digest is stored:
-- the secret exists in the email and nowhere else. Rows are short-lived and
-- swept opportunistically when the next link is issued.
CREATE TABLE stafett_login_tokens (
    id UUID PRIMARY KEY,
    email TEXT NOT NULL CHECK (char_length(email) BETWEEN 3 AND 254),
    digest BYTEA NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    consumed_at TIMESTAMPTZ
);

CREATE UNIQUE INDEX stafett_login_tokens_digest_idx
    ON stafett_login_tokens (digest);

-- Serves the per-address throttle: last_issued_at asks for one email's newest
-- unconsumed link, so the scan starts at this index's leading edge and stops at
-- the first row whose consumed_at is NULL.
CREATE INDEX stafett_login_tokens_email_idx
    ON stafett_login_tokens (email, created_at DESC);

-- Serves the expiry sweep. delete_expired ranges over expires_at with no email
-- to anchor on, so the index above is no use to it.
CREATE INDEX stafett_login_tokens_expiry_idx ON stafett_login_tokens (expires_at);

-- Failed authentication attempts (ADR 0008). Counted across gunicorn workers,
-- which is why this is a table rather than a counter in a process.
--
-- The subject is a SHA-256 digest, never a client address or an email: this is
-- a rate limiter, not a visitor log, and it must not become one.
CREATE TABLE stafett_auth_attempts (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    scope TEXT NOT NULL
        CONSTRAINT stafett_auth_attempts_scope_check
        CHECK (scope IN ('password', 'link_request', 'link_verify')),
    subject_digest BYTEA NOT NULL,
    created_at TIMESTAMPTZ NOT NULL
);

-- Serves the window count, which is the only read.
CREATE INDEX stafett_auth_attempts_lookup_idx
    ON stafett_auth_attempts (scope, subject_digest, created_at DESC);

-- Serves the opportunistic sweep.
CREATE INDEX stafett_auth_attempts_sweep_idx
    ON stafett_auth_attempts (created_at);

-- License keys (ADR 0002). The key itself is a signed JWT shown once and
-- never stored: this row is its metadata, and `id` is the token's `jti`.
-- Revoked, never deleted, so a usage bucket can always name its key.
CREATE TABLE stafett_license_keys (
    id UUID PRIMARY KEY,
    -- Copied into the token as `sub`. No foreign key: an account row is
    -- purged 30 days after a delete, and its keys' history outlives it.
    customer_id TEXT NOT NULL,
    name TEXT NOT NULL
        CONSTRAINT stafett_license_keys_name_check
        CHECK (char_length(name) BETWEEN 1 AND 80),
    issued_at TIMESTAMPTZ NOT NULL,
    revoked_at TIMESTAMPTZ,
    -- When the report endpoint last accepted this key.
    last_report_at TIMESTAMPTZ,
    -- Which of our signing keys signed it, so a rotation can find the keys
    -- still on the old one.
    signing_kid TEXT NOT NULL
);

-- Serves the keys page, which lists one customer's keys newest first.
CREATE INDEX stafett_license_keys_customer_idx
    ON stafett_license_keys (customer_id, issued_at DESC);

-- Usage installs report, one row per key per 5-minute bucket (model doc,
-- "Usage buckets"). Each report carries running totals, and the upsert keeps
-- the GREATEST per counter, so a resend or a stale lower total never
-- decreases a count. Hours, days, and months are aggregates at query time.
CREATE TABLE stafett_usage_buckets (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    -- Copied from the verified key's row at insert, never taken from the
    -- request body. A key never changes customer, so the copy cannot go stale.
    customer_id TEXT NOT NULL,
    license_id UUID NOT NULL REFERENCES stafett_license_keys (id),
    -- UTC, aligned to 5 minutes from 2000-01-01 (date_bin). The endpoint
    -- rejects anything else with 422.
    bucket_start TIMESTAMPTZ NOT NULL,
    -- attempts = delivered + retried + dead is a check on the report, not a
    -- stored column.
    attempts BIGINT NOT NULL
        CONSTRAINT stafett_usage_buckets_attempts_check CHECK (attempts >= 0),
    delivered BIGINT NOT NULL
        CONSTRAINT stafett_usage_buckets_delivered_check CHECK (delivered >= 0),
    retried BIGINT NOT NULL
        CONSTRAINT stafett_usage_buckets_retried_check CHECK (retried >= 0),
    dead BIGINT NOT NULL
        CONSTRAINT stafett_usage_buckets_dead_check CHECK (dead >= 0),
    -- Request body bytes put on the wire, so a retried body counts again.
    delivered_bytes BIGINT NOT NULL
        CONSTRAINT stafett_usage_buckets_bytes_check CHECK (delivered_bytes >= 0),
    received_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    -- The upsert arbiter, and it covers per-key charts.
    CONSTRAINT stafett_usage_buckets_license_bucket_key
        UNIQUE (license_id, bucket_start)
);

-- Per-customer charts and the operator overview. Every per-customer query
-- filters on customer_id (tests/test_security_invariants.py).
CREATE INDEX stafett_usage_buckets_customer_idx
    ON stafett_usage_buckets (customer_id, bucket_start);
