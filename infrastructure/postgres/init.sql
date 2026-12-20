-- PostgreSQL initialization script for NexaPay (Nexora Engine)
CREATE EXTENSION IF NOT EXISTS "pgcrypto";
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

-- Optional least-privilege non-owner runtime role template for hardened production deployments.
-- Alembic migrations run as the schema owner (`nexora`), while application workers/API can connect
-- as `nexora_app` where UPDATE/DELETE/TRUNCATE on immutable ledger_entries & audit_logs remain revoked.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nexora_app') THEN
        CREATE ROLE nexora_app NOINHERIT;
    END IF;
END $$;
