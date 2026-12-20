"""Posting batches, header immutability, scheduled jobs, account-category map, and runtime roles.

Revision ID: 0005_posting_batches_roles
Revises: 0004_security_invariants
Create Date: 2026-12-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy import text
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0005_posting_batches_roles"
down_revision: str | Sequence[str] | None = "0004_security_invariants"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_FROZEN_0005_TRIGGER_STATEMENTS: tuple[str, ...] = (
    """
    CREATE OR REPLACE FUNCTION fn_verify_posting_batch_phase()
    RETURNS TRIGGER AS $$
    DECLARE
        v_tx_type VARCHAR(32);
        v_tx_currency VARCHAR(3);
        v_tx_amount BIGINT;
        v_tx_fee BIGINT;
        v_has_hold BOOLEAN;
    BEGIN
        SELECT tx_type, currency, amount_minor, fee_minor
        INTO v_tx_type, v_tx_currency, v_tx_amount, v_tx_fee
        FROM ledger_transactions
        WHERE id = NEW.transaction_id;

        IF NOT FOUND THEN
            RAISE EXCEPTION 'Posting batch references nonexistent ledger_transaction %', NEW.transaction_id;
        END IF;

        IF NEW.currency IS DISTINCT FROM v_tx_currency THEN
            RAISE EXCEPTION 'Posting batch currency (%) does not match transaction currency (%)', NEW.currency, v_tx_currency;
        END IF;

        IF NEW.principal_minor <> v_tx_amount OR NEW.fee_minor <> v_tx_fee THEN
            RAISE EXCEPTION 'Posting batch principal/fee (%, %) must match transaction header (%, %)',
                NEW.principal_minor, NEW.fee_minor, v_tx_amount, v_tx_fee;
        END IF;

        IF (v_tx_type = 'FUNDING' AND NEW.posting_phase <> 'CREDIT')
           OR (v_tx_type = 'TRANSFER' AND NEW.posting_phase <> 'TRANSFER')
           OR (v_tx_type = 'WITHDRAWAL' AND NEW.posting_phase NOT IN ('HOLD','CAPTURE','RELEASE'))
           OR (v_tx_type = 'MERCHANT_PAYMENT' AND NEW.posting_phase <> 'PAYMENT')
           OR (v_tx_type = 'MERCHANT_SETTLEMENT' AND NEW.posting_phase <> 'SETTLEMENT')
           OR (v_tx_type = 'REFUND' AND NEW.posting_phase <> 'REFUND')
           OR (v_tx_type = 'REVERSAL' AND NEW.posting_phase <> 'REVERSAL')
           OR (v_tx_type = 'ADJUSTMENT' AND NEW.posting_phase <> 'ADJUSTMENT') THEN
            RAISE EXCEPTION 'Posting phase % is invalid for transaction type %', NEW.posting_phase, v_tx_type;
        END IF;

        IF v_tx_type = 'WITHDRAWAL' AND NEW.posting_phase IN ('CAPTURE','RELEASE') THEN
            SELECT EXISTS(
                SELECT 1 FROM ledger_posting_batches
                WHERE transaction_id = NEW.transaction_id AND posting_phase = 'HOLD'
            ) INTO v_has_hold;
            IF NOT v_has_hold THEN
                RAISE EXCEPTION 'Withdrawal % requires an initial HOLD batch before %', NEW.transaction_id, NEW.posting_phase;
            END IF;
        END IF;

        RETURN NEW;
    END;
    $$ LANGUAGE plpgsql;
    """,
    "DROP TRIGGER IF EXISTS trg_verify_posting_batch_phase ON ledger_posting_batches;",
    """
    CREATE TRIGGER trg_verify_posting_batch_phase
    BEFORE INSERT ON ledger_posting_batches
    FOR EACH ROW
    EXECUTE FUNCTION fn_verify_posting_batch_phase();
    """,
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
        v_batch_tx_id UUID;
        v_batch_currency VARCHAR(3);
        v_batch_principal BIGINT;
        v_batch_fee BIGINT;
        v_expected_batch_total BIGINT;
    BEGIN
        SELECT currency INTO v_acct_currency FROM ledger_accounts WHERE id = NEW.account_id;
        IF v_acct_currency IS DISTINCT FROM NEW.currency THEN
            RAISE EXCEPTION 'Ledger entry currency (%) does not match account currency (%)', NEW.currency, v_acct_currency;
        END IF;

        SELECT currency INTO v_tx_currency FROM ledger_transactions WHERE id = NEW.transaction_id;
        IF v_tx_currency IS DISTINCT FROM NEW.currency THEN
            RAISE EXCEPTION 'Ledger entry currency (%) does not match transaction currency (%)', NEW.currency, v_tx_currency;
        END IF;

        SELECT transaction_id, currency, principal_minor, fee_minor
        INTO v_batch_tx_id, v_batch_currency, v_batch_principal, v_batch_fee
        FROM ledger_posting_batches
        WHERE id = NEW.posting_batch_id;

        IF NOT FOUND THEN
            RAISE EXCEPTION 'Ledger entry % references missing posting batch %', NEW.id, NEW.posting_batch_id;
        END IF;
        IF v_batch_tx_id IS DISTINCT FROM NEW.transaction_id THEN
            RAISE EXCEPTION 'Ledger entry posting batch % belongs to transaction %, not %', NEW.posting_batch_id, v_batch_tx_id, NEW.transaction_id;
        END IF;
        IF v_batch_currency IS DISTINCT FROM NEW.currency THEN
            RAISE EXCEPTION 'Ledger entry currency (%) does not match posting batch currency (%)', NEW.currency, v_batch_currency;
        END IF;

        v_expected_batch_total := v_batch_principal + v_batch_fee;

        SELECT
            COALESCE(SUM(CASE WHEN entry_type = 'DEBIT' THEN amount_minor ELSE 0 END), 0),
            COALESCE(SUM(CASE WHEN entry_type = 'CREDIT' THEN amount_minor ELSE 0 END), 0),
            COUNT(*),
            COUNT(DISTINCT currency)
        INTO v_debits, v_credits, v_count, v_currency_count
        FROM ledger_entries
        WHERE posting_batch_id = NEW.posting_batch_id;

        IF v_count < 2 THEN
            RAISE EXCEPTION 'Posting batch % must have at least 2 entries (found %)', NEW.posting_batch_id, v_count;
        END IF;
        IF v_currency_count <> 1 THEN
            RAISE EXCEPTION 'Posting batch % entries must share one currency', NEW.posting_batch_id;
        END IF;
        IF v_debits <> v_credits THEN
            RAISE EXCEPTION 'Posting batch % (tx %) is unbalanced: debits=% credits=%', NEW.posting_batch_id, NEW.transaction_id, v_debits, v_credits;
        END IF;
        IF v_debits <> v_expected_batch_total THEN
            RAISE EXCEPTION 'Posting batch % entry sum (%) must strictly equal batch total (%)', NEW.posting_batch_id, v_debits, v_expected_batch_total;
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
        v_batch_count INTEGER;
        v_debits BIGINT;
        v_credits BIGINT;
    BEGIN
        IF NEW.status IN ('SUCCEEDED', 'PARTIALLY_REFUNDED', 'REFUNDED', 'REVERSED') THEN
            SELECT COUNT(*) INTO v_batch_count
            FROM ledger_posting_batches
            WHERE transaction_id = NEW.id AND status = 'POSTED';

            SELECT
                COUNT(*),
                COALESCE(SUM(CASE WHEN entry_type = 'DEBIT' THEN amount_minor ELSE 0 END), 0),
                COALESCE(SUM(CASE WHEN entry_type = 'CREDIT' THEN amount_minor ELSE 0 END), 0)
            INTO v_count, v_debits, v_credits
            FROM ledger_entries
            WHERE transaction_id = NEW.id;

            IF v_batch_count < 1 OR v_count < 2 THEN
                RAISE EXCEPTION 'Posted ledger transaction % (status=%) must have >= 1 posting batch and >= 2 balanced ledger entries (found %)', NEW.id, NEW.status, v_count;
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
    CREATE OR REPLACE FUNCTION fn_protect_ledger_transaction_header()
    RETURNS TRIGGER AS $$
    DECLARE
        v_has_postings BOOLEAN;
        v_transition_ok BOOLEAN := FALSE;
    BEGIN
        SELECT EXISTS(SELECT 1 FROM ledger_posting_batches WHERE transaction_id = OLD.id)
               OR EXISTS(SELECT 1 FROM ledger_entries WHERE transaction_id = OLD.id)
        INTO v_has_postings;

        IF v_has_postings THEN
            IF NEW.id IS DISTINCT FROM OLD.id
               OR NEW.reference IS DISTINCT FROM OLD.reference
               OR NEW.tx_type IS DISTINCT FROM OLD.tx_type
               OR NEW.currency IS DISTINCT FROM OLD.currency
               OR NEW.amount_minor IS DISTINCT FROM OLD.amount_minor
               OR NEW.fee_minor IS DISTINCT FROM OLD.fee_minor
               OR NEW.initiator_user_id IS DISTINCT FROM OLD.initiator_user_id
               OR NEW.source_wallet_id IS DISTINCT FROM OLD.source_wallet_id
               OR NEW.destination_wallet_id IS DISTINCT FROM OLD.destination_wallet_id
               OR NEW.related_transaction_id IS DISTINCT FROM OLD.related_transaction_id
               OR NEW.created_at IS DISTINCT FROM OLD.created_at
               OR (OLD.external_reference IS NOT NULL AND NEW.external_reference IS DISTINCT FROM OLD.external_reference) THEN
                RAISE EXCEPTION 'Financial header identity of posted ledger_transaction % is immutable', OLD.id;
            END IF;
        END IF;

        IF NEW.refunded_amount_minor < OLD.refunded_amount_minor OR NEW.refunded_amount_minor > OLD.amount_minor THEN
            RAISE EXCEPTION 'Invalid refunded_amount_minor update on transaction % (% -> %, amount=%)',
                OLD.id, OLD.refunded_amount_minor, NEW.refunded_amount_minor, OLD.amount_minor;
        END IF;

        IF NEW.status IS DISTINCT FROM OLD.status THEN
            v_transition_ok := CASE OLD.status
                WHEN 'CREATED' THEN NEW.status IN ('PENDING','PROCESSING','SUCCEEDED','FAILED','CANCELLED')
                WHEN 'PENDING' THEN NEW.status IN ('REQUIRES_ACTION','PROCESSING','SUCCEEDED','FAILED','CANCELLED','EXPIRED','UNKNOWN')
                WHEN 'REQUIRES_ACTION' THEN NEW.status IN ('PROCESSING','SUCCEEDED','FAILED','CANCELLED','EXPIRED')
                WHEN 'PROCESSING' THEN NEW.status IN ('SUCCEEDED','FAILED','UNKNOWN')
                WHEN 'UNKNOWN' THEN NEW.status IN ('SUCCEEDED','FAILED','REVERSED')
                WHEN 'SUCCEEDED' THEN NEW.status IN ('PARTIALLY_REFUNDED','REFUNDED','REVERSED','DISPUTED')
                WHEN 'PARTIALLY_REFUNDED' THEN NEW.status IN ('PARTIALLY_REFUNDED','REFUNDED','DISPUTED')
                WHEN 'DISPUTED' THEN NEW.status IN ('SUCCEEDED','PARTIALLY_REFUNDED','REFUNDED','REVERSED')
                ELSE FALSE
            END;
            IF NOT v_transition_ok THEN
                RAISE EXCEPTION 'Illegal ledger_transaction status transition from % to % on %', OLD.status, NEW.status, OLD.id;
            END IF;
        END IF;

        RETURN NEW;
    END;
    $$ LANGUAGE plpgsql;
    """,
    "DROP TRIGGER IF EXISTS trg_protect_ledger_transaction_header ON ledger_transactions;",
    """
    CREATE TRIGGER trg_protect_ledger_transaction_header
    BEFORE UPDATE ON ledger_transactions
    FOR EACH ROW
    EXECUTE FUNCTION fn_protect_ledger_transaction_header();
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
    CREATE OR REPLACE FUNCTION fn_immutable_posting_batches()
    RETURNS TRIGGER AS $$
    BEGIN
        RAISE EXCEPTION 'ledger_posting_batches are append-only and cannot be updated or deleted';
    END;
    $$ LANGUAGE plpgsql;
    """,
    "DROP TRIGGER IF EXISTS trg_immutable_posting_batches ON ledger_posting_batches;",
    """
    CREATE TRIGGER trg_immutable_posting_batches
    BEFORE UPDATE OR DELETE ON ledger_posting_batches
    FOR EACH ROW
    EXECUTE FUNCTION fn_immutable_posting_batches();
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
    """
    CREATE OR REPLACE FUNCTION fn_forbid_delete_transactions()
    RETURNS TRIGGER AS $$
    BEGIN
        RAISE EXCEPTION 'ledger_transactions cannot be deleted';
    END;
    $$ LANGUAGE plpgsql;
    """,
    "DROP TRIGGER IF EXISTS trg_no_delete_ledger_transactions ON ledger_transactions;",
    """
    CREATE TRIGGER trg_no_delete_ledger_transactions
    BEFORE DELETE ON ledger_transactions
    FOR EACH ROW
    EXECUTE FUNCTION fn_forbid_delete_transactions();
    """,
    """
    CREATE OR REPLACE FUNCTION fn_forbid_truncate()
    RETURNS TRIGGER AS $$
    BEGIN
        RAISE EXCEPTION 'TRUNCATE is forbidden on immutable financial audit table %', TG_TABLE_NAME;
    END;
    $$ LANGUAGE plpgsql;
    """,
    "DROP TRIGGER IF EXISTS trg_no_truncate_ledger_entries ON ledger_entries;",
    """
    CREATE TRIGGER trg_no_truncate_ledger_entries
    BEFORE TRUNCATE ON ledger_entries
    FOR EACH STATEMENT
    EXECUTE FUNCTION fn_forbid_truncate();
    """,
    "DROP TRIGGER IF EXISTS trg_no_truncate_posting_batches ON ledger_posting_batches;",
    """
    CREATE TRIGGER trg_no_truncate_posting_batches
    BEFORE TRUNCATE ON ledger_posting_batches
    FOR EACH STATEMENT
    EXECUTE FUNCTION fn_forbid_truncate();
    """,
    "DROP TRIGGER IF EXISTS trg_no_truncate_ledger_transactions ON ledger_transactions;",
    """
    CREATE TRIGGER trg_no_truncate_ledger_transactions
    BEFORE TRUNCATE ON ledger_transactions
    FOR EACH STATEMENT
    EXECUTE FUNCTION fn_forbid_truncate();
    """,
    "DROP TRIGGER IF EXISTS trg_no_truncate_audit_logs ON audit_logs;",
    """
    CREATE TRIGGER trg_no_truncate_audit_logs
    BEFORE TRUNCATE ON audit_logs
    FOR EACH STATEMENT
    EXECUTE FUNCTION fn_forbid_truncate();
    """,
    """
    CREATE OR REPLACE FUNCTION fn_verify_wb_ownership()
    RETURNS TRIGGER AS $$
    DECLARE
        v_acct_wallet_id UUID;
        v_acct_currency VARCHAR(3);
    BEGIN
        SELECT wallet_id, currency INTO v_acct_wallet_id, v_acct_currency
        FROM ledger_accounts WHERE id = NEW.account_id;
        IF v_acct_wallet_id IS DISTINCT FROM NEW.wallet_id OR v_acct_currency IS DISTINCT FROM NEW.currency THEN
            RAISE EXCEPTION 'wallet_balances (wallet_id=%, currency=%) does not match ledger_accounts (wallet_id=%, currency=%)',
                NEW.wallet_id, NEW.currency, v_acct_wallet_id, v_acct_currency;
        END IF;
        RETURN NEW;
    END;
    $$ LANGUAGE plpgsql;
    """,
    "DROP TRIGGER IF EXISTS trg_verify_wb_ownership ON wallet_balances;",
    """
    CREATE TRIGGER trg_verify_wb_ownership
    BEFORE INSERT OR UPDATE ON wallet_balances
    FOR EACH ROW
    EXECUTE FUNCTION fn_verify_wb_ownership();
    """,
    "REVOKE UPDATE, DELETE, TRUNCATE ON ledger_entries, ledger_posting_batches, audit_logs FROM PUBLIC;",
    "REVOKE DELETE, TRUNCATE ON ledger_transactions FROM PUBLIC;",
)

_FROZEN_0005_ROLE_PRIVILEGES: str = """
    DO $$
    BEGIN
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nexora_app') THEN
            EXECUTE 'GRANT USAGE ON SCHEMA public TO nexora_app';
            EXECUTE 'GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO nexora_app';
            EXECUTE 'GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO nexora_app';
            EXECUTE 'REVOKE UPDATE, DELETE, TRUNCATE ON TABLE ledger_entries FROM nexora_app, PUBLIC';
            EXECUTE 'GRANT SELECT, INSERT ON TABLE ledger_entries TO nexora_app';
            EXECUTE 'REVOKE UPDATE, DELETE, TRUNCATE ON TABLE ledger_posting_batches FROM nexora_app, PUBLIC';
            EXECUTE 'GRANT SELECT, INSERT ON TABLE ledger_posting_batches TO nexora_app';
            EXECUTE 'REVOKE UPDATE, DELETE, TRUNCATE ON TABLE audit_logs FROM nexora_app, PUBLIC';
            EXECUTE 'GRANT SELECT, INSERT ON TABLE audit_logs TO nexora_app';
            EXECUTE 'REVOKE DELETE, TRUNCATE ON TABLE ledger_transactions FROM nexora_app, PUBLIC';
            EXECUTE 'GRANT SELECT, INSERT, UPDATE ON TABLE ledger_transactions TO nexora_app';
            EXECUTE 'REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON TABLE alembic_version FROM nexora_app';
        END IF;
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nexora_readonly') THEN
            EXECUTE 'GRANT USAGE ON SCHEMA public TO nexora_readonly';
            EXECUTE 'GRANT SELECT ON ALL TABLES IN SCHEMA public TO nexora_readonly';
        END IF;
    END $$;
"""


def upgrade() -> None:
    # 1. Immutable ledger_posting_batches table binding every ledger leg to an explicit phase
    op.create_table(
        "ledger_posting_batches",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("transaction_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("posting_phase", sa.String(length=32), nullable=False),
        sa.Column("batch_sequence", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("principal_minor", sa.BigInteger(), nullable=False),
        sa.Column("fee_minor", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("operation_reference", sa.String(length=128), nullable=False, unique=True),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="POSTED"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["transaction_id"], ["ledger_transactions.id"], ondelete="RESTRICT"),
        sa.CheckConstraint(
            "posting_phase IN ('CREDIT','TRANSFER','HOLD','CAPTURE','RELEASE','PAYMENT','SETTLEMENT','REFUND','REVERSAL','FEE','ADJUSTMENT')",
            name="chk_posting_batch_phase",
        ),
        sa.CheckConstraint(
            "principal_minor > 0 AND principal_minor <= 100000000000000",
            name="chk_posting_batch_principal_bounds",
        ),
        sa.CheckConstraint(
            "fee_minor >= 0 AND fee_minor <= 100000000000000",
            name="chk_posting_batch_fee_bounds",
        ),
        sa.CheckConstraint(
            "currency IN ('INR','USD','EUR','GBP','SGD','AED','JPY','BHD')",
            name="chk_posting_batch_currency",
        ),
        sa.CheckConstraint("status IN ('POSTED')", name="chk_posting_batch_status"),
        sa.UniqueConstraint("transaction_id", "posting_phase", name="uq_posting_batch_tx_phase"),
    )
    op.create_index("idx_posting_batches_tx", "ledger_posting_batches", ["transaction_id", "batch_sequence"], unique=False)
    op.create_index(
        "uq_posting_batch_withdrawal_terminal",
        "ledger_posting_batches",
        ["transaction_id"],
        unique=True,
        postgresql_where=sa.text("posting_phase IN ('CAPTURE','RELEASE')"),
    )
    op.create_index(
        "uq_posting_batch_single_phase",
        "ledger_posting_batches",
        ["transaction_id"],
        unique=True,
        postgresql_where=sa.text("posting_phase NOT IN ('HOLD','CAPTURE','RELEASE')"),
    )

    # 2. Add posting_batch_id to ledger_entries cleanly, backfill existing rows if any, then tighten NOT NULL
    op.execute(text("ALTER TABLE ledger_entries ADD COLUMN IF NOT EXISTS posting_batch_id UUID"))
    op.execute(
        text(
            """
            INSERT INTO ledger_posting_batches (
                id, transaction_id, posting_phase, batch_sequence,
                principal_minor, fee_minor, currency, operation_reference, status, created_at
            )
            SELECT DISTINCT ON (lt.id)
                gen_random_uuid(),
                lt.id,
                CASE lt.tx_type
                    WHEN 'FUNDING' THEN 'CREDIT'
                    WHEN 'TRANSFER' THEN 'TRANSFER'
                    WHEN 'WITHDRAWAL' THEN 'HOLD'
                    WHEN 'MERCHANT_PAYMENT' THEN 'PAYMENT'
                    WHEN 'MERCHANT_SETTLEMENT' THEN 'SETTLEMENT'
                    WHEN 'REFUND' THEN 'REFUND'
                    WHEN 'REVERSAL' THEN 'REVERSAL'
                    ELSE 'ADJUSTMENT'
                END,
                1,
                lt.amount_minor,
                lt.fee_minor,
                lt.currency,
                lt.reference || ':MIG0005:' || lt.id::text,
                'POSTED',
                lt.created_at
            FROM ledger_transactions lt
            WHERE EXISTS (
                SELECT 1 FROM ledger_entries le WHERE le.transaction_id = lt.id AND le.posting_batch_id IS NULL
            )
            ON CONFLICT (transaction_id, posting_phase) DO NOTHING
            """
        )
    )
    # Temporarily bypass immutable update guard strictly for schema backfill, then re-enable immediately
    op.execute(
        text(
            "DO $$ BEGIN "
            "IF EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'trg_immutable_ledger_entries') THEN "
            "ALTER TABLE ledger_entries DISABLE TRIGGER trg_immutable_ledger_entries; "
            "END IF; "
            "END $$;"
        )
    )
    op.execute(
        text(
            """
            UPDATE ledger_entries le
            SET posting_batch_id = b.id
            FROM ledger_posting_batches b
            WHERE b.transaction_id = le.transaction_id
              AND le.posting_batch_id IS NULL
            """
        )
    )
    op.execute(
        text(
            "DO $$ BEGIN "
            "IF EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'trg_immutable_ledger_entries') THEN "
            "ALTER TABLE ledger_entries ENABLE TRIGGER trg_immutable_ledger_entries; "
            "END IF; "
            "END $$;"
        )
    )
    op.execute(text("ALTER TABLE ledger_entries ALTER COLUMN posting_batch_id SET NOT NULL"))
    op.execute(
        text(
            "DO $$ BEGIN "
            "IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'fk_ledger_entries_posting_batch') THEN "
            "ALTER TABLE ledger_entries ADD CONSTRAINT fk_ledger_entries_posting_batch "
            "FOREIGN KEY (posting_batch_id) REFERENCES ledger_posting_batches (id) ON DELETE RESTRICT; "
            "END IF; "
            "END $$;"
        )
    )
    op.create_index("idx_ledger_batch", "ledger_entries", ["posting_batch_id"], unique=False)

    # 3. Durable scheduled_jobs table
    op.create_table(
        "scheduled_jobs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("job_type", sa.String(length=64), nullable=False),
        sa.Column("aggregate_id", sa.String(length=128), nullable=False),
        sa.Column("payload_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("attempt_count", sa.Integer(), nullable=False),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column("run_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("locked_by", sa.String(length=64), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.String(length=500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("status IN ('PENDING','PROCESSING','COMPLETED','FAILED')", name="chk_scheduled_job_status"),
        sa.CheckConstraint("attempt_count >= 0", name="chk_scheduled_job_attempts"),
    )
    op.create_index("ix_scheduled_jobs_aggregate_id", "scheduled_jobs", ["aggregate_id"], unique=False)
    op.create_index("idx_scheduled_jobs_due", "scheduled_jobs", ["status", "next_attempt_at"], unique=False)
    op.create_index("idx_scheduled_jobs_lease", "scheduled_jobs", ["status", "lease_expires_at"], unique=False)

    # 4. Enforce account_type -> (accounting_category, normal_balance) & one active hold per transaction
    op.execute(
        text(
            "DO $$ BEGIN "
            "IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'chk_ledger_acct_category_normal_map') THEN "
            "ALTER TABLE ledger_accounts ADD CONSTRAINT chk_ledger_acct_category_normal_map "
            "CHECK ("
            "(account_type IN ('WALLET_AVAILABLE','WALLET_HELD') AND accounting_category = 'LIABILITY' AND normal_balance = 'CREDIT') "
            "OR (account_type IN ('SYSTEM_EXTERNAL_FUNDING','SYSTEM_EXTERNAL_WITHDRAWAL','SYSTEM_SETTLEMENT_CLEARING') AND accounting_category = 'ASSET' AND normal_balance = 'DEBIT') "
            "OR (account_type = 'SYSTEM_FEE_REVENUE' AND accounting_category = 'REVENUE' AND normal_balance = 'CREDIT') "
            "OR (account_type = 'SYSTEM_ADJUSTMENT' AND accounting_category = 'EQUITY' AND normal_balance = 'CREDIT')"
            "); "
            "END IF; "
            "END $$;"
        )
    )
    op.execute(
        text(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_active_hold_per_tx "
            "ON transaction_holds (transaction_id) WHERE status = 'ACTIVE'"
        )
    )

    # 5. Install frozen 0005 posting-batch & header-immutability triggers and runtime role grants
    for stmt in _FROZEN_0005_TRIGGER_STATEMENTS:
        op.execute(text(stmt))
    op.execute(text(_FROZEN_0005_ROLE_PRIVILEGES))


def downgrade() -> None:
    op.execute(text("DROP TRIGGER IF EXISTS trg_no_truncate_ledger_transactions ON ledger_transactions"))
    op.execute(text("DROP TRIGGER IF EXISTS trg_no_delete_ledger_transactions ON ledger_transactions"))
    op.execute(text("DROP FUNCTION IF EXISTS fn_forbid_delete_transactions()"))
    op.execute(text("DROP TRIGGER IF EXISTS trg_protect_ledger_transaction_header ON ledger_transactions"))
    op.execute(text("DROP FUNCTION IF EXISTS fn_protect_ledger_transaction_header()"))
    op.execute(text("DROP TRIGGER IF EXISTS trg_no_truncate_posting_batches ON ledger_posting_batches"))
    op.execute(text("DROP TRIGGER IF EXISTS trg_immutable_posting_batches ON ledger_posting_batches"))
    op.execute(text("DROP FUNCTION IF EXISTS fn_immutable_posting_batches()"))
    op.execute(text("DROP TRIGGER IF EXISTS trg_verify_posting_batch_phase ON ledger_posting_batches"))
    op.execute(text("DROP FUNCTION IF EXISTS fn_verify_posting_batch_phase()"))

    op.execute(text("DROP INDEX IF EXISTS uq_active_hold_per_tx"))
    op.execute(text("ALTER TABLE ledger_accounts DROP CONSTRAINT IF EXISTS chk_ledger_acct_category_normal_map"))
    op.drop_table("scheduled_jobs")
    op.execute(text("DROP INDEX IF EXISTS idx_ledger_batch"))
    op.execute(text("ALTER TABLE ledger_entries DROP CONSTRAINT IF EXISTS fk_ledger_entries_posting_batch"))
    op.execute(text("ALTER TABLE ledger_entries DROP COLUMN IF EXISTS posting_batch_id"))
    op.drop_table("ledger_posting_batches")

    # Restore 0004 entry/tx balance triggers
    for stmt in (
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
    ):
        op.execute(text(stmt))
