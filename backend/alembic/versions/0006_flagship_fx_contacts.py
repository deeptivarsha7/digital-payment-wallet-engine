"""Flagship multi-currency FX liquidity/quotes/conversions and saved beneficiaries schema.

Revision ID: 0006_flagship_fx_contacts
Revises: 0005_posting_batches_roles
Create Date: 2026-12-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy import text
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0006_flagship_fx_contacts"
down_revision: str | Sequence[str] | None = "0005_posting_batches_roles"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. Saved Beneficiaries / Trusted Contacts
    op.create_table(
        "beneficiaries",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("beneficiary_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("nickname", sa.String(length=80), nullable=True),
        sa.Column("is_favorite", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("last_paid_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["beneficiary_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "beneficiary_user_id", name="uq_user_beneficiary"),
        sa.CheckConstraint("user_id <> beneficiary_user_id", name="chk_beneficiary_not_self"),
    )
    op.create_index(
        "idx_beneficiaries_user_fav",
        "beneficiaries",
        ["user_id", "is_favorite", "last_paid_at"],
        unique=False,
    )

    # 2. Time-Bounded FX Quotes & Dual-Currency FX Conversions
    op.create_table(
        "fx_quotes",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("quote_reference", sa.String(length=64), nullable=False, unique=True),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_currency", sa.String(length=3), nullable=False),
        sa.Column("target_currency", sa.String(length=3), nullable=False),
        sa.Column("gross_source_minor", sa.BigInteger(), nullable=False),
        sa.Column("fee_minor", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("net_source_minor", sa.BigInteger(), nullable=False),
        sa.Column("target_amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("exchange_rate_str", sa.String(length=32), nullable=False),
        sa.Column("fee_bps", sa.Integer(), nullable=False, server_default="35"),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="OPEN"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("source_currency <> target_currency", name="chk_fx_quote_distinct_currencies"),
        sa.CheckConstraint("gross_source_minor > 0 AND gross_source_minor <= 100000000000000", name="chk_fx_quote_gross_pos"),
        sa.CheckConstraint("fee_minor >= 0", name="chk_fx_quote_fee_non_neg"),
        sa.CheckConstraint("net_source_minor > 0", name="chk_fx_quote_net_pos"),
        sa.CheckConstraint("target_amount_minor > 0", name="chk_fx_quote_target_pos"),
        sa.CheckConstraint("fee_bps >= 0 AND fee_bps <= 1000", name="chk_fx_quote_fee_bps"),
        sa.CheckConstraint("status IN ('OPEN','EXECUTED','EXPIRED')", name="chk_fx_quote_status"),
    )
    op.create_index("idx_fx_quotes_user_created", "fx_quotes", ["user_id", "created_at"], unique=False)

    op.create_table(
        "fx_conversions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("conversion_reference", sa.String(length=64), nullable=False, unique=True),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("quote_id", postgresql.UUID(as_uuid=True), nullable=True, unique=True),
        sa.Column("source_wallet_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("destination_wallet_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_currency", sa.String(length=3), nullable=False),
        sa.Column("target_currency", sa.String(length=3), nullable=False),
        sa.Column("gross_source_minor", sa.BigInteger(), nullable=False),
        sa.Column("fee_minor", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("net_source_minor", sa.BigInteger(), nullable=False),
        sa.Column("target_amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("exchange_rate_str", sa.String(length=32), nullable=False),
        sa.Column("sell_transaction_id", postgresql.UUID(as_uuid=True), nullable=False, unique=True),
        sa.Column("buy_transaction_id", postgresql.UUID(as_uuid=True), nullable=False, unique=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["quote_id"], ["fx_quotes.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["source_wallet_id"], ["wallets.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["destination_wallet_id"], ["wallets.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["sell_transaction_id"], ["ledger_transactions.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["buy_transaction_id"], ["ledger_transactions.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("source_currency <> target_currency", name="chk_fx_conv_distinct_currencies"),
        sa.CheckConstraint("gross_source_minor > 0", name="chk_fx_conv_gross_pos"),
        sa.CheckConstraint("fee_minor >= 0", name="chk_fx_conv_fee_non_neg"),
        sa.CheckConstraint("net_source_minor > 0", name="chk_fx_conv_net_pos"),
        sa.CheckConstraint("target_amount_minor > 0", name="chk_fx_conv_target_pos"),
    )
    op.create_index("idx_fx_conversions_user_created", "fx_conversions", ["user_id", "created_at"], unique=False)

    # 3. Expand ledger_accounts & ledger_posting_batches constraints for SYSTEM_FX_LIQUIDITY + FX phases
    op.execute(text("ALTER TABLE ledger_accounts DROP CONSTRAINT IF EXISTS chk_ledger_account_type"))
    op.execute(
        text(
            "ALTER TABLE ledger_accounts ADD CONSTRAINT chk_ledger_account_type CHECK ("
            "account_type IN ('WALLET_AVAILABLE','WALLET_HELD','SYSTEM_EXTERNAL_FUNDING',"
            "'SYSTEM_EXTERNAL_WITHDRAWAL','SYSTEM_FEE_REVENUE','SYSTEM_SETTLEMENT_CLEARING','SYSTEM_FX_LIQUIDITY','SYSTEM_ADJUSTMENT')"
            ")"
        )
    )
    op.execute(text("ALTER TABLE ledger_accounts DROP CONSTRAINT IF EXISTS chk_ledger_acct_category_normal_map"))
    op.execute(
        text(
            "ALTER TABLE ledger_accounts ADD CONSTRAINT chk_ledger_acct_category_normal_map CHECK ("
            "(account_type IN ('WALLET_AVAILABLE','WALLET_HELD') AND accounting_category = 'LIABILITY' AND normal_balance = 'CREDIT') "
            "OR (account_type IN ('SYSTEM_EXTERNAL_FUNDING','SYSTEM_EXTERNAL_WITHDRAWAL','SYSTEM_SETTLEMENT_CLEARING','SYSTEM_FX_LIQUIDITY') AND accounting_category = 'ASSET' AND normal_balance = 'DEBIT') "
            "OR (account_type = 'SYSTEM_FEE_REVENUE' AND accounting_category = 'REVENUE' AND normal_balance = 'CREDIT') "
            "OR (account_type = 'SYSTEM_ADJUSTMENT' AND accounting_category = 'EQUITY' AND normal_balance = 'CREDIT')"
            ")"
        )
    )
    op.execute(text("ALTER TABLE ledger_posting_batches DROP CONSTRAINT IF EXISTS chk_posting_batch_phase"))
    op.execute(
        text(
            "ALTER TABLE ledger_posting_batches ADD CONSTRAINT chk_posting_batch_phase CHECK ("
            "posting_phase IN ('CREDIT','TRANSFER','HOLD','CAPTURE','RELEASE','PAYMENT','SETTLEMENT','REFUND','REVERSAL','FX_SELL','FX_BUY','FEE','ADJUSTMENT')"
            ")"
        )
    )

    # 4. Update frozen posting-batch trigger function to accept FX_SELL and FX_BUY phases
    op.execute(
        text(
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
                   OR (v_tx_type = 'FX_SELL' AND NEW.posting_phase <> 'FX_SELL')
                   OR (v_tx_type = 'FX_BUY' AND NEW.posting_phase <> 'FX_BUY')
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
            """
        )
    )

    # 5. Grant runtime & readonly roles permissions on newly added tables
    op.execute(
        text(
            """
            DO $$
            BEGIN
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nexora_app') THEN
                    EXECUTE 'GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE beneficiaries, fx_quotes, fx_conversions TO nexora_app';
                END IF;
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nexora_readonly') THEN
                    EXECUTE 'GRANT SELECT ON TABLE beneficiaries, fx_quotes, fx_conversions TO nexora_readonly';
                END IF;
            END $$;
            """
        )
    )


def downgrade() -> None:
    op.execute(
        text(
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
            """
        )
    )
    op.execute(text("ALTER TABLE ledger_posting_batches DROP CONSTRAINT IF EXISTS chk_posting_batch_phase"))
    op.execute(
        text(
            "ALTER TABLE ledger_posting_batches ADD CONSTRAINT chk_posting_batch_phase CHECK ("
            "posting_phase IN ('CREDIT','TRANSFER','HOLD','CAPTURE','RELEASE','PAYMENT','SETTLEMENT','REFUND','REVERSAL','FEE','ADJUSTMENT')"
            ")"
        )
    )
    # Remove unused zero-activity SYSTEM_FX_LIQUIDITY shell accounts before tightening constraints
    op.execute(
        text(
            "DELETE FROM wallet_balances wb USING ledger_accounts la "
            "WHERE wb.account_id = la.id AND la.account_type = 'SYSTEM_FX_LIQUIDITY' "
            "AND NOT EXISTS (SELECT 1 FROM ledger_entries le WHERE le.account_id = la.id)"
        )
    )
    op.execute(
        text(
            "DELETE FROM ledger_accounts la WHERE la.account_type = 'SYSTEM_FX_LIQUIDITY' "
            "AND NOT EXISTS (SELECT 1 FROM ledger_entries le WHERE le.account_id = la.id)"
        )
    )
    op.execute(text("ALTER TABLE ledger_accounts DROP CONSTRAINT IF EXISTS chk_ledger_acct_category_normal_map"))
    op.execute(
        text(
            "ALTER TABLE ledger_accounts ADD CONSTRAINT chk_ledger_acct_category_normal_map CHECK ("
            "(account_type IN ('WALLET_AVAILABLE','WALLET_HELD') AND accounting_category = 'LIABILITY' AND normal_balance = 'CREDIT') "
            "OR (account_type IN ('SYSTEM_EXTERNAL_FUNDING','SYSTEM_EXTERNAL_WITHDRAWAL','SYSTEM_SETTLEMENT_CLEARING') AND accounting_category = 'ASSET' AND normal_balance = 'DEBIT') "
            "OR (account_type = 'SYSTEM_FEE_REVENUE' AND accounting_category = 'REVENUE' AND normal_balance = 'CREDIT') "
            "OR (account_type = 'SYSTEM_ADJUSTMENT' AND accounting_category = 'EQUITY' AND normal_balance = 'CREDIT')"
            ")"
        )
    )
    op.execute(text("ALTER TABLE ledger_accounts DROP CONSTRAINT IF EXISTS chk_ledger_account_type"))
    op.execute(
        text(
            "ALTER TABLE ledger_accounts ADD CONSTRAINT chk_ledger_account_type CHECK ("
            "account_type IN ('WALLET_AVAILABLE','WALLET_HELD','SYSTEM_EXTERNAL_FUNDING',"
            "'SYSTEM_EXTERNAL_WITHDRAWAL','SYSTEM_FEE_REVENUE','SYSTEM_SETTLEMENT_CLEARING','SYSTEM_ADJUSTMENT')"
            ")"
        )
    )
    op.drop_index("idx_fx_conversions_user_created", table_name="fx_conversions")
    op.drop_table("fx_conversions")
    op.drop_index("idx_fx_quotes_user_created", table_name="fx_quotes")
    op.drop_table("fx_quotes")
    op.drop_index("idx_beneficiaries_user_fav", table_name="beneficiaries")
    op.drop_table("beneficiaries")
