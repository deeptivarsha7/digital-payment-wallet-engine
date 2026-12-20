"""Idempotent PostgreSQL least-privilege grant statements applied after schema migrations."""

RUNTIME_ROLE_PRIVILEGE_STATEMENTS: list[str] = [
    """
    DO $$
    BEGIN
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nexora_app') THEN
            EXECUTE 'GRANT USAGE ON SCHEMA public TO nexora_app';
            EXECUTE 'GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO nexora_app';
            EXECUTE 'GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO nexora_app';
            IF EXISTS (SELECT 1 FROM pg_class WHERE relname = 'ledger_entries') THEN
                EXECUTE 'REVOKE UPDATE, DELETE, TRUNCATE ON TABLE ledger_entries FROM nexora_app, PUBLIC';
                EXECUTE 'GRANT SELECT, INSERT ON TABLE ledger_entries TO nexora_app';
            END IF;
            IF EXISTS (SELECT 1 FROM pg_class WHERE relname = 'ledger_posting_batches') THEN
                EXECUTE 'REVOKE UPDATE, DELETE, TRUNCATE ON TABLE ledger_posting_batches FROM nexora_app, PUBLIC';
                EXECUTE 'GRANT SELECT, INSERT ON TABLE ledger_posting_batches TO nexora_app';
            END IF;
            IF EXISTS (SELECT 1 FROM pg_class WHERE relname = 'audit_logs') THEN
                EXECUTE 'REVOKE UPDATE, DELETE, TRUNCATE ON TABLE audit_logs FROM nexora_app, PUBLIC';
                EXECUTE 'GRANT SELECT, INSERT ON TABLE audit_logs TO nexora_app';
            END IF;
            IF EXISTS (SELECT 1 FROM pg_class WHERE relname = 'ledger_transactions') THEN
                EXECUTE 'REVOKE DELETE, TRUNCATE ON TABLE ledger_transactions FROM nexora_app, PUBLIC';
                EXECUTE 'GRANT SELECT, INSERT, UPDATE ON TABLE ledger_transactions TO nexora_app';
            END IF;
            IF EXISTS (SELECT 1 FROM pg_class WHERE relname = 'alembic_version') THEN
                EXECUTE 'REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON TABLE alembic_version FROM nexora_app';
            END IF;
        END IF;

        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nexora_readonly') THEN
            EXECUTE 'GRANT USAGE ON SCHEMA public TO nexora_readonly';
            EXECUTE 'GRANT SELECT ON ALL TABLES IN SCHEMA public TO nexora_readonly';
        END IF;
    END $$;
    """,
]
