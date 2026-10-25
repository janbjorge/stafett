-- The portal's schema (stafett.dev): accounts, login links, and auth
-- attempts. License keys and usage reports are deferred (ADR 0002). Pre-alpha:
-- one file, applied once. The model is notes/self-host-model.md, "Portal".
--
-- Customer installs never run this. Their data plane is pgqueuer's own
-- schema, installed by `stafett-worker setup` (ADR 0004).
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
