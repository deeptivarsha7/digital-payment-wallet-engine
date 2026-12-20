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
from nexora.core.db_roles import RUNTIME_ROLE_PRIVILEGE_STATEMENTS
from nexora.core.db_triggers import PG_INVARIANT_STATEMENTS

revision: str = "0005_posting_batches_roles"
down_revision: str | Sequence[str] | None = "0004_security_invariants"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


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

    # 5. Install 0005 posting-batch & header-immutability triggers and runtime role grants
    for stmt in PG_INVARIANT_STATEMENTS:
        op.execute(text(stmt))
    for stmt in RUNTIME_ROLE_PRIVILEGE_STATEMENTS:
        op.execute(text(stmt))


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
