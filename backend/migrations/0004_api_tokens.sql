-- API tokens issued from the control plane.
--
-- Only the SHA-256 digest of a secret is stored, so a leaked table cannot be
-- replayed against the API. `prefix` exists purely so the dashboard can show a
-- recognisable, masked fragment; the full secret is displayed once at creation
-- and is never retrievable again.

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

-- Authentication looks a token up by digest on every API request.
CREATE UNIQUE INDEX IF NOT EXISTS stafett_api_tokens_digest_idx
    ON stafett_api_tokens (digest);

CREATE INDEX IF NOT EXISTS stafett_api_tokens_tenant_created_idx
    ON stafett_api_tokens (tenant_id, created_at DESC);
