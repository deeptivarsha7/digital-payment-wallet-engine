-- PostgreSQL initialization script for NexaPay (Nexora Ledger Engine)
CREATE EXTENSION IF NOT EXISTS "pgcrypto";
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

-- Separate database responsibilities:
--   nexora_migrator : schema owner executing Alembic DDL migrations
--   nexora_app      : least-privilege runtime API & worker role (SELECT/INSERT only on immutable tables)
--   nexora_readonly : operational audit & read-only investigation role
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nexora_migrator') THEN
        CREATE ROLE nexora_migrator WITH LOGIN NOINHERIT;
    ELSE
        ALTER ROLE nexora_migrator WITH LOGIN NOINHERIT;
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nexora_app') THEN
        CREATE ROLE nexora_app WITH LOGIN NOINHERIT;
    ELSE
        ALTER ROLE nexora_app WITH LOGIN NOINHERIT;
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nexora_readonly') THEN
        CREATE ROLE nexora_readonly WITH LOGIN NOINHERIT;
    ELSE
        ALTER ROLE nexora_readonly WITH LOGIN NOINHERIT;
    END IF;
END $$;
