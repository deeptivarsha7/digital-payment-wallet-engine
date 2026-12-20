"""Initial Nexora Wallet schema with explicit DDL and initial double-entry ledger triggers.

Revision ID: 0001_initial_nexora
Revises:
Create Date: 2026-11-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy import text
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0001_initial_nexora"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_INITIAL_TRIGGERS_SQL: tuple[str, ...] = (
    """
    CREATE OR REPLACE FUNCTION fn_verify_balanced_ledger_tx()
    RETURNS TRIGGER AS $$
    DECLARE
        v_debits BIGINT;
        v_credits BIGINT;
        v_count INTEGER;
        v_currency_count INTEGER;
        v_acct_currency VARCHAR(3);
        v_tx_currency VARCHAR(3);
    BEGIN
        SELECT currency INTO v_acct_currency FROM ledger_accounts WHERE id = NEW.account_id;
        IF v_acct_currency IS DISTINCT FROM NEW.currency THEN
            RAISE EXCEPTION 'Ledger entry currency (%) does not match account currency (%)', NEW.currency, v_acct_currency;
        END IF;

        SELECT currency INTO v_tx_currency FROM ledger_transactions WHERE id = NEW.transaction_id;
        IF v_tx_currency IS DISTINCT FROM NEW.currency THEN
            RAISE EXCEPTION 'Ledger entry currency (%) does not match transaction currency (%)', NEW.currency, v_tx_currency;
        END IF;

        SELECT
            COALESCE(SUM(CASE WHEN entry_type = 'DEBIT' THEN amount_minor ELSE 0 END), 0),
            COALESCE(SUM(CASE WHEN entry_type = 'CREDIT' THEN amount_minor ELSE 0 END), 0),
            COUNT(*),
            COUNT(DISTINCT currency)
        INTO v_debits, v_credits, v_count, v_currency_count
        FROM ledger_entries
        WHERE transaction_id = NEW.transaction_id;

        IF v_count < 2 THEN
            RAISE EXCEPTION 'Ledger transaction % must have at least 2 entries (found %)', NEW.transaction_id, v_count;
        END IF;
        IF v_currency_count <> 1 THEN
            RAISE EXCEPTION 'Ledger transaction % entries must share one currency', NEW.transaction_id;
        END IF;
        IF v_debits <> v_credits THEN
            RAISE EXCEPTION 'Ledger transaction % is unbalanced: debits=% credits=%', NEW.transaction_id, v_debits, v_credits;
        END IF;
        RETURN NULL;
    END;
    $$ LANGUAGE plpgsql;
    """,
    "DROP TRIGGER IF EXISTS trg_verify_balanced_ledger_tx ON ledger_entries;",
    """
    CREATE CONSTRAINT TRIGGER trg_verify_balanced_ledger_tx
    AFTER INSERT ON ledger_entries
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW
    EXECUTE FUNCTION fn_verify_balanced_ledger_tx();
    """,
    """
    CREATE OR REPLACE FUNCTION fn_verify_posted_tx_has_entries()
    RETURNS TRIGGER AS $$
    DECLARE
        v_count INTEGER;
        v_debits BIGINT;
        v_credits BIGINT;
    BEGIN
        IF NEW.status IN ('SUCCEEDED', 'PARTIALLY_REFUNDED', 'REFUNDED', 'REVERSED') THEN
            SELECT
                COUNT(*),
                COALESCE(SUM(CASE WHEN entry_type = 'DEBIT' THEN amount_minor ELSE 0 END), 0),
                COALESCE(SUM(CASE WHEN entry_type = 'CREDIT' THEN amount_minor ELSE 0 END), 0)
            INTO v_count, v_debits, v_credits
            FROM ledger_entries
            WHERE transaction_id = NEW.id;

            IF v_count < 2 THEN
                RAISE EXCEPTION 'Posted ledger transaction % (status=%) must have >= 2 balanced ledger entries (found %)', NEW.id, NEW.status, v_count;
            END IF;
            IF v_debits <> v_credits THEN
                RAISE EXCEPTION 'Posted ledger transaction % (status=%) is unbalanced: debits=% credits=%', NEW.id, NEW.status, v_debits, v_credits;
            END IF;
        END IF;
        RETURN NULL;
    END;
    $$ LANGUAGE plpgsql;
    """,
    "DROP TRIGGER IF EXISTS trg_verify_posted_tx_has_entries ON ledger_transactions;",
    """
    CREATE CONSTRAINT TRIGGER trg_verify_posted_tx_has_entries
    AFTER INSERT OR UPDATE OF status ON ledger_transactions
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW
    EXECUTE FUNCTION fn_verify_posted_tx_has_entries();
    """,
    """
    CREATE OR REPLACE FUNCTION fn_immutable_ledger_entries()
    RETURNS TRIGGER AS $$
    BEGIN
        RAISE EXCEPTION 'ledger_entries are immutable and cannot be updated or deleted; create a reversal or compensating transaction instead';
    END;
    $$ LANGUAGE plpgsql;
    """,
    "DROP TRIGGER IF EXISTS trg_immutable_ledger_entries ON ledger_entries;",
    """
    CREATE TRIGGER trg_immutable_ledger_entries
    BEFORE UPDATE OR DELETE ON ledger_entries
    FOR EACH ROW
    EXECUTE FUNCTION fn_immutable_ledger_entries();
    """,
    """
    CREATE OR REPLACE FUNCTION fn_immutable_audit_logs()
    RETURNS TRIGGER AS $$
    BEGIN
        RAISE EXCEPTION 'audit_logs are append-only and cannot be updated or deleted';
    END;
    $$ LANGUAGE plpgsql;
    """,
    "DROP TRIGGER IF EXISTS trg_immutable_audit_logs ON audit_logs;",
    """
    CREATE TRIGGER trg_immutable_audit_logs
    BEFORE UPDATE OR DELETE ON audit_logs
    FOR EACH ROW
    EXECUTE FUNCTION fn_immutable_audit_logs();
    """,
)


def upgrade() -> None:
    op.create_table(
        'audit_logs',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('actor_user_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('actor_role', sa.String(length=32), nullable=True),
        sa.Column('action', sa.String(length=80), nullable=False),
        sa.Column('target_type', sa.String(length=48), nullable=False),
        sa.Column('target_id', sa.String(length=64), nullable=False),
        sa.Column('reason', sa.String(length=500), nullable=True),
        sa.Column('previous_state', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('new_state', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('request_id', sa.String(length=64), nullable=True),
        sa.Column('ip_address', sa.String(length=64), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('idx_audit_actor', 'audit_logs', ['actor_user_id', 'created_at'], unique=False)
    op.create_index('idx_audit_target', 'audit_logs', ['target_type', 'target_id', 'created_at'], unique=False)

    op.create_table(
        'idempotency_records',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('user_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('operation', sa.String(length=64), nullable=False),
        sa.Column('idempotency_key', sa.String(length=128), nullable=False),
        sa.Column('request_hash', sa.String(length=64), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('resource_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('response_status_code', sa.Integer(), nullable=True),
        sa.Column('response_body', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.CheckConstraint("status IN ('IN_PROGRESS','COMPLETED','FAILED')", name='chk_idempotency_status'),
        sa.UniqueConstraint('user_id', 'operation', 'idempotency_key', name='uq_idempotency_scope'),
    )

    op.create_table(
        'outbox_events',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('aggregate_type', sa.String(length=64), nullable=False),
        sa.Column('aggregate_id', sa.String(length=64), nullable=False),
        sa.Column('event_type', sa.String(length=80), nullable=False),
        sa.Column('topic', sa.String(length=120), nullable=False),
        sa.Column('partition_key', sa.String(length=64), nullable=False),
        sa.Column('payload', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('retry_count', sa.Integer(), nullable=False),
        sa.Column('next_retry_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('last_error', sa.String(length=500), nullable=True),
        sa.Column('delivery_channel', sa.String(length=32), nullable=True),
        sa.Column('published_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status IN ('PENDING','RETRYING','PUBLISHED','POISON')", name='chk_outbox_status'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('idx_outbox_pending', 'outbox_events', ['status', 'next_retry_at', 'created_at'], unique=False)

    op.create_table(
        'processed_events',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('event_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('consumer_group', sa.String(length=64), nullable=False),
        sa.Column('processed_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('event_id', 'consumer_group', name='uq_processed_event_consumer'),
    )

    op.create_table(
        'provider_transactions',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('provider_reference', sa.String(length=128), nullable=False, unique=True),
        sa.Column('operation_type', sa.String(length=24), nullable=False),
        sa.Column('internal_transaction_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('amount_minor', sa.BigInteger(), nullable=False),
        sa.Column('currency', sa.String(length=3), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('sim_mode', sa.String(length=32), nullable=False),
        sa.Column('failure_reason', sa.String(length=255), nullable=True),
        sa.Column('settled_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint('amount_minor > 0', name='chk_provider_tx_amount_pos'),
        sa.PrimaryKeyConstraint('id'),
        sa.CheckConstraint("operation_type IN ('FUNDING','WITHDRAWAL')", name='chk_provider_op_type'),
        sa.CheckConstraint("status IN ('PENDING','SUCCEEDED','FAILED','UNKNOWN')", name='chk_provider_tx_status'),
    )
    op.create_index('ix_provider_transactions_internal_transaction_id', 'provider_transactions', ['internal_transaction_id'], unique=False)

    op.create_table(
        'reconciliation_runs',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('triggered_by_user_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('total_checked', sa.Integer(), nullable=False),
        sa.Column('matched_count', sa.Integer(), nullable=False),
        sa.Column('unmatched_count', sa.Integer(), nullable=False),
        sa.Column('amount_mismatch_count', sa.Integer(), nullable=False),
        sa.Column('status_mismatch_count', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.CheckConstraint("status IN ('RUNNING','COMPLETED','FAILED')", name='chk_recon_run_status'),
        sa.PrimaryKeyConstraint('id'),
    )

    op.create_table(
        'users',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('email', sa.String(length=255), nullable=False, unique=True),
        sa.Column('phone', sa.String(length=32), nullable=False, unique=True),
        sa.Column('full_name', sa.String(length=150), nullable=False),
        sa.Column('role', sa.String(length=32), nullable=False),
        sa.Column('status', sa.String(length=32), nullable=False),
        sa.Column('email_verified', sa.Boolean(), nullable=False),
        sa.Column('phone_verified', sa.Boolean(), nullable=False),
        sa.Column('failed_login_attempts', sa.Integer(), nullable=False),
        sa.Column('locked_until', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.CheckConstraint("status IN ('PENDING_VERIFICATION','ACTIVE','LOCKED','SUSPENDED')", name='chk_users_status'),
        sa.CheckConstraint("role IN ('CUSTOMER','MERCHANT','SUPPORT_AGENT','FINANCE_OPERATOR','ADMIN','SUPER_ADMIN')", name='chk_users_role'),
    )
    op.create_index('ix_users_email', 'users', ['email'], unique=True)
    op.create_index('ix_users_phone', 'users', ['phone'], unique=True)

    op.create_table(
        'webhook_events',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('provider_event_id', sa.String(length=128), nullable=False, unique=True),
        sa.Column('provider_reference', sa.String(length=128), nullable=False),
        sa.Column('event_type', sa.String(length=48), nullable=False),
        sa.Column('payload', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('signature_verified', sa.Boolean(), nullable=False),
        sa.Column('processing_status', sa.String(length=32), nullable=False),
        sa.Column('error_message', sa.String(length=500), nullable=True),
        sa.Column('received_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('processed_at', sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_webhook_events_provider_reference', 'webhook_events', ['provider_reference'], unique=False)

    op.create_table(
        'notifications',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('user_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('event_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('title', sa.String(length=160), nullable=False),
        sa.Column('message', sa.String(length=500), nullable=False),
        sa.Column('category', sa.String(length=40), nullable=False),
        sa.Column('severity', sa.String(length=16), nullable=False),
        sa.Column('is_read', sa.Boolean(), nullable=False),
        sa.Column('metadata_json', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('idx_notifications_user_read', 'notifications', ['user_id', 'is_read', 'created_at'], unique=False)

    op.create_table(
        'payment_methods',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('user_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('method_type', sa.String(length=32), nullable=False),
        sa.Column('label', sa.String(length=100), nullable=False),
        sa.Column('masked_identifier', sa.String(length=64), nullable=False),
        sa.Column('provider_token', sa.String(length=128), nullable=False),
        sa.Column('is_verified', sa.Boolean(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("method_type IN ('BANK_ACCOUNT','DEBIT_CARD','UPI_GATEWAY')", name='chk_payment_method_type'),
        sa.PrimaryKeyConstraint('id'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    )
    op.create_index('ix_payment_methods_user_id', 'payment_methods', ['user_id'], unique=False)

    op.create_table(
        'spending_budgets',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('user_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('category', sa.String(length=32), nullable=False),
        sa.Column('currency', sa.String(length=3), nullable=False),
        sa.Column('monthly_limit_minor', sa.BigInteger(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('user_id', 'category', 'currency', name='uq_budget_user_cat_curr'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.CheckConstraint('monthly_limit_minor > 0', name='chk_budget_limit_pos'),
    )

    op.create_table(
        'user_credentials',
        sa.Column('user_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('password_hash', sa.String(length=512), nullable=False),
        sa.Column('mfa_enabled', sa.Boolean(), nullable=False),
        sa.Column('mfa_secret', sa.String(length=64), nullable=True),
        sa.Column('transaction_pin_hash', sa.String(length=512), nullable=True),
        sa.Column('email_otp_hash', sa.String(length=128), nullable=True),
        sa.Column('email_otp_expires_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('phone_otp_hash', sa.String(length=128), nullable=True),
        sa.Column('phone_otp_expires_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('reset_token_hash', sa.String(length=128), nullable=True),
        sa.Column('reset_token_expires_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('user_id'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    )

    op.create_table(
        'user_sessions',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('user_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('token_family_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('refresh_token_hash', sa.String(length=128), nullable=False, unique=True),
        sa.Column('device_name', sa.String(length=120), nullable=False),
        sa.Column('ip_address', sa.String(length=64), nullable=True),
        sa.Column('user_agent', sa.String(length=300), nullable=True),
        sa.Column('is_revoked', sa.Boolean(), nullable=False),
        sa.Column('revoked_reason', sa.String(length=120), nullable=True),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('last_seen_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('idx_user_sessions_user', 'user_sessions', ['user_id', 'is_revoked'], unique=False)

    op.create_table(
        'wallets',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('wallet_reference', sa.String(length=40), nullable=False, unique=True),
        sa.Column('user_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('currency', sa.String(length=3), nullable=False),
        sa.Column('label', sa.String(length=60), nullable=False),
        sa.Column('is_default', sa.Boolean(), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('frozen_reason', sa.String(length=255), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status IN ('ACTIVE','FROZEN','SUSPENDED','CLOSED')", name='chk_wallets_status'),
        sa.PrimaryKeyConstraint('id'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='RESTRICT'),
        sa.UniqueConstraint('user_id', 'currency', 'label', name='uq_wallet_user_currency_label'),
    )
    op.create_index('idx_wallet_user', 'wallets', ['user_id'], unique=False)

    op.create_table(
        'ledger_accounts',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('account_code', sa.String(length=64), nullable=False, unique=True),
        sa.Column('wallet_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('account_type', sa.String(length=40), nullable=False),
        sa.Column('currency', sa.String(length=3), nullable=False),
        sa.Column('is_system', sa.Boolean(), nullable=False),
        sa.Column('allow_negative', sa.Boolean(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['wallet_id'], ['wallets.id'], ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id'),
        sa.CheckConstraint("account_type IN ('WALLET_AVAILABLE','WALLET_HELD','SYSTEM_EXTERNAL_FUNDING','SYSTEM_EXTERNAL_WITHDRAWAL','SYSTEM_FEE_REVENUE','SYSTEM_SETTLEMENT_CLEARING','SYSTEM_ADJUSTMENT')", name='chk_ledger_account_type'),
        sa.UniqueConstraint('wallet_id', 'account_type', name='uq_ledger_account_wallet_type'),
    )
    op.create_index('idx_ledger_accounts_system', 'ledger_accounts', ['is_system', 'account_type', 'currency'], unique=False)

    op.create_table(
        'ledger_transactions',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('reference', sa.String(length=64), nullable=False, unique=True),
        sa.Column('tx_type', sa.String(length=32), nullable=False),
        sa.Column('status', sa.String(length=32), nullable=False),
        sa.Column('currency', sa.String(length=3), nullable=False),
        sa.Column('amount_minor', sa.BigInteger(), nullable=False),
        sa.Column('fee_minor', sa.BigInteger(), nullable=False),
        sa.Column('refunded_amount_minor', sa.BigInteger(), nullable=False),
        sa.Column('initiator_user_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('source_wallet_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('destination_wallet_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('related_transaction_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('external_reference', sa.String(length=128), nullable=True, unique=True),
        sa.Column('category', sa.String(length=32), nullable=False),
        sa.Column('description', sa.String(length=500), nullable=True),
        sa.Column('metadata_json', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint('fee_minor >= 0', name='chk_tx_fee_non_negative'),
        sa.ForeignKeyConstraint(['related_transaction_id'], ['ledger_transactions.id'], ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id'),
        sa.ForeignKeyConstraint(['source_wallet_id'], ['wallets.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['destination_wallet_id'], ['wallets.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['initiator_user_id'], ['users.id'], ondelete='RESTRICT'),
        sa.CheckConstraint("status IN ('CREATED','PENDING','REQUIRES_ACTION','PROCESSING','SUCCEEDED','FAILED','CANCELLED','EXPIRED','UNKNOWN','REVERSED','PARTIALLY_REFUNDED','REFUNDED','DISPUTED')", name='chk_tx_status'),
    )
    op.create_index('idx_transaction_status', 'ledger_transactions', ['status'], unique=False)
    op.create_index('idx_tx_active_pending', 'ledger_transactions', ['status', 'created_at'], unique=False, postgresql_where=sa.text("status IN ('PENDING','PROCESSING','UNKNOWN','REQUIRES_ACTION')"))
    op.create_index('idx_tx_dest_time', 'ledger_transactions', ['destination_wallet_id', 'created_at'], unique=False)
    op.create_index('idx_tx_initiator_time', 'ledger_transactions', ['initiator_user_id', 'created_at'], unique=False)
    op.create_index('idx_tx_source_time', 'ledger_transactions', ['source_wallet_id', 'created_at'], unique=False)

    op.create_table(
        'merchants',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('owner_user_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('wallet_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('merchant_code', sa.String(length=48), nullable=False, unique=True),
        sa.Column('business_name', sa.String(length=150), nullable=False),
        sa.Column('category', sa.String(length=32), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('webhook_url', sa.String(length=300), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['owner_user_id'], ['users.id'], ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id'),
        sa.ForeignKeyConstraint(['wallet_id'], ['wallets.id'], ondelete='RESTRICT'),
        sa.CheckConstraint("status IN ('ACTIVE','SUSPENDED')", name='chk_merchant_status'),
    )
    op.create_index('ix_merchants_owner_user_id', 'merchants', ['owner_user_id'], unique=False)

    op.create_table(
        'recurring_payments',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('user_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('source_wallet_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('recipient_user_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('amount_minor', sa.BigInteger(), nullable=False),
        sa.Column('currency', sa.String(length=3), nullable=False),
        sa.Column('frequency', sa.String(length=16), nullable=False),
        sa.Column('description', sa.String(length=255), nullable=True),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('next_run_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('last_run_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('execution_count', sa.Integer(), nullable=False),
        sa.Column('max_executions', sa.Integer(), nullable=True),
        sa.Column('last_error', sa.String(length=255), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['recipient_user_id'], ['users.id'], ondelete='RESTRICT'),
        sa.CheckConstraint('amount_minor > 0', name='chk_recurring_amount_pos'),
        sa.CheckConstraint("status IN ('ACTIVE','PAUSED','CANCELLED','COMPLETED')", name='chk_recurring_status'),
        sa.CheckConstraint("frequency IN ('DAILY','WEEKLY','MONTHLY')", name='chk_recurring_freq'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id'),
        sa.ForeignKeyConstraint(['source_wallet_id'], ['wallets.id'], ondelete='RESTRICT'),
    )
    op.create_index('idx_recurring_due', 'recurring_payments', ['status', 'next_run_at'], unique=False)
    op.create_index('ix_recurring_payments_user_id', 'recurring_payments', ['user_id'], unique=False)

    op.create_table(
        'transaction_limits',
        sa.Column('wallet_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('per_transaction_limit_minor', sa.BigInteger(), nullable=False),
        sa.Column('daily_limit_minor', sa.BigInteger(), nullable=False),
        sa.Column('monthly_limit_minor', sa.BigInteger(), nullable=False),
        sa.Column('require_step_up_above_minor', sa.BigInteger(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint('daily_limit_minor >= per_transaction_limit_minor', name='chk_limit_daily_ge_tx'),
        sa.ForeignKeyConstraint(['wallet_id'], ['wallets.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('wallet_id'),
        sa.CheckConstraint('monthly_limit_minor >= daily_limit_minor', name='chk_limit_monthly_ge_daily'),
        sa.CheckConstraint('per_transaction_limit_minor > 0', name='chk_limit_per_tx_pos'),
    )

    op.create_table(
        'merchant_payment_links',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('merchant_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('reference', sa.String(length=64), nullable=False, unique=True),
        sa.Column('amount_minor', sa.BigInteger(), nullable=True),
        sa.Column('currency', sa.String(length=3), nullable=False),
        sa.Column('description', sa.String(length=255), nullable=True),
        sa.Column('qr_payload', sa.String(length=512), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.CheckConstraint('amount_minor IS NULL OR amount_minor > 0', name='chk_mpl_amount_pos'),
        sa.ForeignKeyConstraint(['merchant_id'], ['merchants.id'], ondelete='CASCADE'),
        sa.CheckConstraint("status IN ('ACTIVE','PAID','EXPIRED')", name='chk_mpl_status'),
    )
    op.create_index('ix_merchant_payment_links_merchant_id', 'merchant_payment_links', ['merchant_id'], unique=False)

    op.create_table(
        'merchant_settlements',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('merchant_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('transaction_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('amount_minor', sa.BigInteger(), nullable=False),
        sa.Column('currency', sa.String(length=3), nullable=False),
        sa.Column('bank_reference', sa.String(length=64), nullable=False, unique=True),
        sa.Column('status', sa.String(length=24), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['transaction_id'], ['ledger_transactions.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['merchant_id'], ['merchants.id'], ondelete='RESTRICT'),
        sa.CheckConstraint('amount_minor > 0', name='chk_settlement_amount_pos'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_merchant_settlements_merchant_id', 'merchant_settlements', ['merchant_id'], unique=False)

    op.create_table(
        'payment_requests',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('reference', sa.String(length=48), nullable=False, unique=True),
        sa.Column('requester_user_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('payer_user_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('requester_wallet_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('amount_minor', sa.BigInteger(), nullable=False),
        sa.Column('currency', sa.String(length=3), nullable=False),
        sa.Column('description', sa.String(length=255), nullable=True),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('linked_transaction_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['requester_wallet_id'], ['wallets.id'], ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id'),
        sa.CheckConstraint('amount_minor > 0', name='chk_payment_request_amount_pos'),
        sa.ForeignKeyConstraint(['payer_user_id'], ['users.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['linked_transaction_id'], ['ledger_transactions.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['requester_user_id'], ['users.id'], ondelete='RESTRICT'),
        sa.CheckConstraint("status IN ('PENDING','ACCEPTED','DECLINED','CANCELLED','EXPIRED')", name='chk_payment_request_status'),
    )
    op.create_index('idx_pr_payer_status', 'payment_requests', ['payer_user_id', 'status'], unique=False)
    op.create_index('idx_pr_requester_status', 'payment_requests', ['requester_user_id', 'status'], unique=False)

    op.create_table(
        'reconciliation_discrepancies',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('run_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('provider_reference', sa.String(length=128), nullable=False),
        sa.Column('internal_transaction_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('discrepancy_type', sa.String(length=32), nullable=False),
        sa.Column('provider_status', sa.String(length=32), nullable=True),
        sa.Column('internal_status', sa.String(length=32), nullable=True),
        sa.Column('provider_amount_minor', sa.BigInteger(), nullable=True),
        sa.Column('internal_amount_minor', sa.BigInteger(), nullable=True),
        sa.Column('currency', sa.String(length=3), nullable=False),
        sa.Column('resolution_status', sa.String(length=32), nullable=False),
        sa.Column('resolution_note', sa.String(length=500), nullable=True),
        sa.Column('resolved_by_user_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('resolved_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("discrepancy_type IN ('MATCHED','STATUS_MISMATCH','AMOUNT_MISMATCH','MISSING_INTERNAL','MISSING_PROVIDER')", name='chk_recon_discrepancy_type'),
        sa.PrimaryKeyConstraint('id'),
        sa.ForeignKeyConstraint(['internal_transaction_id'], ['ledger_transactions.id'], ondelete='SET NULL'),
        sa.CheckConstraint("resolution_status IN ('OPEN','RESOLVED_RECOVERED','RESOLVED_IGNORED','ESCALATED')", name='chk_recon_resolution_status'),
        sa.ForeignKeyConstraint(['run_id'], ['reconciliation_runs.id'], ondelete='CASCADE'),
    )
    op.create_index('ix_reconciliation_discrepancies_provider_reference', 'reconciliation_discrepancies', ['provider_reference'], unique=False)
    op.create_index('ix_reconciliation_discrepancies_run_id', 'reconciliation_discrepancies', ['run_id'], unique=False)

    op.create_table(
        'refunds',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('reference', sa.String(length=48), nullable=False, unique=True),
        sa.Column('original_transaction_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('refund_transaction_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('initiated_by_user_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('amount_minor', sa.BigInteger(), nullable=False),
        sa.Column('currency', sa.String(length=3), nullable=False),
        sa.Column('reason', sa.String(length=255), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint('amount_minor > 0', name='chk_refund_amount_positive'),
        sa.ForeignKeyConstraint(['refund_transaction_id'], ['ledger_transactions.id'], ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id'),
        sa.CheckConstraint("status IN ('PENDING','SUCCEEDED','FAILED')", name='chk_refund_status'),
        sa.ForeignKeyConstraint(['original_transaction_id'], ['ledger_transactions.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['initiated_by_user_id'], ['users.id'], ondelete='RESTRICT'),
    )
    op.create_index('ix_refunds_original_transaction_id', 'refunds', ['original_transaction_id'], unique=False)

    op.create_table(
        'risk_assessments',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('user_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('wallet_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('operation', sa.String(length=40), nullable=False),
        sa.Column('amount_minor', sa.BigInteger(), nullable=False),
        sa.Column('currency', sa.String(length=3), nullable=False),
        sa.Column('decision', sa.String(length=32), nullable=False),
        sa.Column('risk_score', sa.Integer(), nullable=False),
        sa.Column('reason_codes', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('metadata_json', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('transaction_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('reviewed_by_admin_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('review_note', sa.String(length=255), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("decision IN ('ALLOW','REQUIRE_STEP_UP_AUTH','REVIEW','REJECT')", name='chk_risk_decision'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['transaction_id'], ['ledger_transactions.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['wallet_id'], ['wallets.id'], ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_risk_assessments_user_id', 'risk_assessments', ['user_id'], unique=False)

    op.create_table(
        'transaction_holds',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('wallet_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('transaction_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('amount_minor', sa.BigInteger(), nullable=False),
        sa.Column('currency', sa.String(length=3), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('reason', sa.String(length=255), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['wallet_id'], ['wallets.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['transaction_id'], ['ledger_transactions.id'], ondelete='RESTRICT'),
        sa.CheckConstraint("status IN ('ACTIVE','CAPTURED','RELEASED','EXPIRED')", name='chk_hold_status'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('idx_holds_wallet_status', 'transaction_holds', ['wallet_id', 'status'], unique=False)

    op.create_table(
        'transaction_state_history',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('transaction_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('from_status', sa.String(length=32), nullable=True),
        sa.Column('to_status', sa.String(length=32), nullable=False),
        sa.Column('reason', sa.String(length=255), nullable=True),
        sa.Column('actor_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('metadata_json', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['transaction_id'], ['ledger_transactions.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('idx_tx_history_tx', 'transaction_state_history', ['transaction_id', 'created_at'], unique=False)

    op.create_table(
        'wallet_balances',
        sa.Column('account_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('wallet_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('currency', sa.String(length=3), nullable=False),
        sa.Column('balance_minor', sa.BigInteger(), nullable=False),
        sa.Column('version', sa.BigInteger(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['account_id'], ['ledger_accounts.id'], ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('account_id'),
        sa.CheckConstraint('wallet_id IS NULL OR balance_minor >= 0', name='chk_wallet_balance_non_negative'),
        sa.ForeignKeyConstraint(['wallet_id'], ['wallets.id'], ondelete='RESTRICT'),
    )
    op.create_index('idx_wallet_balances_wallet', 'wallet_balances', ['wallet_id'], unique=False)

    op.create_table(
        'disputes',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('reference', sa.String(length=48), nullable=False, unique=True),
        sa.Column('transaction_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('raised_by_user_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('reason_code', sa.String(length=64), nullable=False),
        sa.Column('description', sa.String(length=1000), nullable=False),
        sa.Column('status', sa.String(length=32), nullable=False),
        sa.Column('resolution_note', sa.String(length=500), nullable=True),
        sa.Column('resolved_by_user_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('linked_refund_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('resolved_at', sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("status IN ('OPEN','UNDER_REVIEW','RESOLVED_REFUNDED','RESOLVED_REJECTED','CLOSED')", name='chk_dispute_status'),
        sa.ForeignKeyConstraint(['raised_by_user_id'], ['users.id'], ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id'),
        sa.ForeignKeyConstraint(['linked_refund_id'], ['refunds.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['resolved_by_user_id'], ['users.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['transaction_id'], ['ledger_transactions.id'], ondelete='RESTRICT'),
    )
    op.create_index('ix_disputes_raised_by_user_id', 'disputes', ['raised_by_user_id'], unique=False)
    op.create_index('ix_disputes_transaction_id', 'disputes', ['transaction_id'], unique=False)

    op.create_table(
        'ledger_entries',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('transaction_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('account_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('entry_type', sa.String(length=10), nullable=False),
        sa.Column('amount_minor', sa.BigInteger(), nullable=False),
        sa.Column('currency', sa.String(length=3), nullable=False),
        sa.Column('balance_after_minor', sa.BigInteger(), nullable=False),
        sa.Column('description', sa.String(length=255), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.CheckConstraint("entry_type IN ('DEBIT','CREDIT')", name='chk_ledger_entry_type'),
        sa.ForeignKeyConstraint(['account_id'], ['ledger_accounts.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['transaction_id'], ['ledger_transactions.id'], ondelete='RESTRICT'),
    )
    op.create_index('idx_ledger_account_time', 'ledger_entries', ['account_id', 'created_at'], unique=False)
    op.create_index('idx_ledger_tx', 'ledger_entries', ['transaction_id'], unique=False)
    for stmt in _INITIAL_TRIGGERS_SQL:
        op.execute(text(stmt))


def downgrade() -> None:
    for stmt in (
        "DROP TRIGGER IF EXISTS trg_immutable_audit_logs ON audit_logs;",
        "DROP FUNCTION IF EXISTS fn_immutable_audit_logs();",
        "DROP TRIGGER IF EXISTS trg_immutable_ledger_entries ON ledger_entries;",
        "DROP FUNCTION IF EXISTS fn_immutable_ledger_entries();",
        "DROP TRIGGER IF EXISTS trg_verify_posted_tx_has_entries ON ledger_transactions;",
        "DROP FUNCTION IF EXISTS fn_verify_posted_tx_has_entries();",
        "DROP TRIGGER IF EXISTS trg_verify_balanced_ledger_tx ON ledger_entries;",
        "DROP FUNCTION IF EXISTS fn_verify_balanced_ledger_tx();",
    ):
        op.execute(text(stmt))
    op.drop_table('ledger_entries')
    op.drop_table('disputes')
    op.drop_table('wallet_balances')
    op.drop_table('transaction_state_history')
    op.drop_table('transaction_holds')
    op.drop_table('risk_assessments')
    op.drop_table('refunds')
    op.drop_table('reconciliation_discrepancies')
    op.drop_table('payment_requests')
    op.drop_table('merchant_settlements')
    op.drop_table('merchant_payment_links')
    op.drop_table('transaction_limits')
    op.drop_table('recurring_payments')
    op.drop_table('merchants')
    op.drop_table('ledger_transactions')
    op.drop_table('ledger_accounts')
    op.drop_table('wallets')
    op.drop_table('user_sessions')
    op.drop_table('user_credentials')
    op.drop_table('spending_budgets')
    op.drop_table('payment_methods')
    op.drop_table('notifications')
    op.drop_table('webhook_events')
    op.drop_table('users')
    op.drop_table('reconciliation_runs')
    op.drop_table('provider_transactions')
    op.drop_table('processed_events')
    op.drop_table('outbox_events')
    op.drop_table('idempotency_records')
    op.drop_table('audit_logs')
