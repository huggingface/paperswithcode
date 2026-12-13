-- Per-account API keys and quota accounts (see backend/services/api_keys.py).
-- Only a SHA-256 hash of each key secret is stored. Quotas belong to the
-- account, so every key of one Hugging Face subject shares one allowance.
-- Environment-owned private state: run as postgres once with
-- search_path=staging,public and once for public. Idempotent.
BEGIN;

DO $$
BEGIN
    IF current_schema() NOT IN ('staging', 'public') THEN
        RAISE EXCEPTION
            'add_api_keys.sql must run with search_path staging,public or public';
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS api_keys (
    id BIGSERIAL PRIMARY KEY,
    owner_hf_subject VARCHAR(255) NOT NULL,
    name VARCHAR(100) NOT NULL,
    prefix VARCHAR(16) NOT NULL,
    secret_hash CHAR(64) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_used_at TIMESTAMPTZ,
    revoked_at TIMESTAMPTZ,
    CONSTRAINT uq_api_keys_prefix UNIQUE (prefix),
    CONSTRAINT uq_api_keys_secret_hash UNIQUE (secret_hash)
);
CREATE INDEX IF NOT EXISTS idx_api_keys_owner_active
    ON api_keys (owner_hf_subject) WHERE revoked_at IS NULL;

CREATE TABLE IF NOT EXISTS api_quota_accounts (
    owner_hf_subject VARCHAR(255) PRIMARY KEY,
    tier VARCHAR(16) NOT NULL DEFAULT 'standard',
    per_minute INTEGER,
    per_hour INTEGER,
    per_day INTEGER,
    per_month INTEGER,
    note TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_by VARCHAR(255),
    CONSTRAINT api_quota_accounts_tier_check CHECK (tier IN ('standard', 'partner')),
    CONSTRAINT api_quota_accounts_overrides_check CHECK (
        (per_minute IS NULL OR per_minute >= 0)
        AND (per_hour IS NULL OR per_hour >= 0)
        AND (per_day IS NULL OR per_day >= 0)
        AND (per_month IS NULL OR per_month >= 0)
    )
);

DO $$
BEGIN
    IF current_schema() = 'staging' THEN
        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pwc_staging')
           OR NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pwc_staging_owner') THEN
            RAISE EXCEPTION 'staging API key migration requires staging roles';
        END IF;
        ALTER TABLE api_keys OWNER TO pwc_staging_owner;
        ALTER TABLE api_quota_accounts OWNER TO pwc_staging_owner;
        ALTER SEQUENCE api_keys_id_seq OWNER TO pwc_staging_owner;
        GRANT SELECT, INSERT, UPDATE, DELETE ON api_keys, api_quota_accounts TO pwc_staging;
        GRANT USAGE, SELECT ON SEQUENCE api_keys_id_seq TO pwc_staging;
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'paperswithcode_user') THEN
            REVOKE ALL ON api_keys, api_quota_accounts FROM paperswithcode_user;
            REVOKE ALL ON SEQUENCE api_keys_id_seq FROM paperswithcode_user;
        END IF;
    ELSE
        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'paperswithcode_user') THEN
            RAISE EXCEPTION 'production API key migration requires paperswithcode_user';
        END IF;
        ALTER TABLE api_keys OWNER TO paperswithcode_user;
        ALTER TABLE api_quota_accounts OWNER TO paperswithcode_user;
        ALTER SEQUENCE api_keys_id_seq OWNER TO paperswithcode_user;
        GRANT SELECT, INSERT, UPDATE, DELETE ON api_keys, api_quota_accounts
            TO paperswithcode_user;
        GRANT USAGE, SELECT ON SEQUENCE api_keys_id_seq TO paperswithcode_user;
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pwc_staging') THEN
            REVOKE ALL ON api_keys, api_quota_accounts FROM pwc_staging;
            REVOKE ALL ON SEQUENCE api_keys_id_seq FROM pwc_staging;
        END IF;
    END IF;
END $$;

COMMIT;
