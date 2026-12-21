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
            IF EXISTS (SELECT 1 FROM pg_class WHERE relname = 'wallet_balances') THEN
                EXECUTE 'REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON TABLE wallet_balances FROM nexora_app, PUBLIC';
                EXECUTE 'GRANT SELECT ON TABLE wallet_balances TO nexora_app';
            END IF;
            IF EXISTS (SELECT 1 FROM pg_proc WHERE proname = 'fn_lock_and_read_wallet_balances') THEN
                EXECUTE 'REVOKE ALL ON FUNCTION fn_lock_and_read_wallet_balances(UUID[]) FROM PUBLIC';
                EXECUTE 'GRANT EXECUTE ON FUNCTION fn_lock_and_read_wallet_balances(UUID[]) TO nexora_app';
            END IF;
            IF EXISTS (SELECT 1 FROM pg_proc WHERE proname = 'fn_init_wallet_balance_projection') THEN
                EXECUTE 'REVOKE ALL ON FUNCTION fn_init_wallet_balance_projection(UUID, UUID, VARCHAR) FROM PUBLIC';
                EXECUTE 'GRANT EXECUTE ON FUNCTION fn_init_wallet_balance_projection(UUID, UUID, VARCHAR) TO nexora_app';
            END IF;
            IF EXISTS (SELECT 1 FROM pg_proc WHERE proname = 'fn_apply_wallet_balance_projection') THEN
                EXECUTE 'REVOKE ALL ON FUNCTION fn_apply_wallet_balance_projection(UUID, BIGINT, BIGINT, TIMESTAMPTZ) FROM PUBLIC';
                EXECUTE 'GRANT EXECUTE ON FUNCTION fn_apply_wallet_balance_projection(UUID, BIGINT, BIGINT, TIMESTAMPTZ) TO nexora_app';
            END IF;
            IF EXISTS (SELECT 1 FROM pg_class WHERE relname = 'alembic_version') THEN
                EXECUTE 'REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON TABLE alembic_version FROM nexora_app';
            END IF;
        END IF;

        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nexora_readonly') THEN
            EXECUTE 'GRANT USAGE ON SCHEMA public TO nexora_readonly';
            EXECUTE 'GRANT SELECT ON ALL TABLES IN SCHEMA public TO nexora_readonly';
            -- Restrict credential & session secrets so reporting roles cannot read hashes/OTP/MFA secrets
            IF EXISTS (SELECT 1 FROM pg_class WHERE relname = 'user_credentials') THEN
                EXECUTE 'REVOKE SELECT ON TABLE user_credentials FROM nexora_readonly, PUBLIC';
                EXECUTE 'GRANT SELECT (user_id, mfa_enabled, require_pin_on_payments, otp_failed_attempts, pin_failed_attempts, pin_locked_until, updated_at) ON TABLE user_credentials TO nexora_readonly';
            END IF;
            IF EXISTS (SELECT 1 FROM pg_class WHERE relname = 'user_sessions') THEN
                EXECUTE 'REVOKE SELECT ON TABLE user_sessions FROM nexora_readonly, PUBLIC';
                EXECUTE 'GRANT SELECT (id, user_id, token_family_id, device_name, ip_address, is_revoked, revoked_reason, expires_at, last_seen_at, created_at) ON TABLE user_sessions TO nexora_readonly';
            END IF;
        END IF;
    END $$;
    """,
]
