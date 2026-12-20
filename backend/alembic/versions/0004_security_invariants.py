"""Security & financial invariant hardening: MFA column sizing, composite FK, partial unique indexes, and triggers.

Revision ID: 0004_security_invariants
Revises: 0003_audit_remediation
Create Date: 2026-12-20
"""

from collections.abc import Sequence

from sqlalchemy import text

from alembic import op
from nexora.core.db_triggers import PG_INVARIANT_STATEMENTS

revision: str = "0004_security_invariants"
down_revision: str | Sequence[str] | None = "0003_audit_remediation"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. Widen user_credentials.mfa_secret for authenticated Fernet ciphertexts (enc:v1:...)
    op.execute(text("ALTER TABLE user_credentials ALTER COLUMN mfa_secret TYPE VARCHAR(256)"))

    # 2. Enforce wallet_balances (account_id, currency) matches ledger_accounts (id, currency)
    op.execute(
        text(
            "DO $$ BEGIN "
            "IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'uq_ledger_account_id_currency') THEN "
            "ALTER TABLE ledger_accounts ADD CONSTRAINT uq_ledger_account_id_currency UNIQUE (id, currency); "
            "END IF; "
            "IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'fk_wb_account_currency') THEN "
            "ALTER TABLE wallet_balances ADD CONSTRAINT fk_wb_account_currency "
            "FOREIGN KEY (account_id, currency) REFERENCES ledger_accounts (id, currency) ON DELETE CASCADE; "
            "END IF; "
            "END $$;"
        )
    )

    # 3. Prevent duplicate OPEN/UNDER_REVIEW disputes on one transaction under concurrency
    op.execute(
        text(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_open_dispute_per_tx "
            "ON disputes (transaction_id) WHERE status IN ('OPEN','UNDER_REVIEW')"
        )
    )

    # 4. Prevent duplicate OPEN reconciliation discrepancies on concurrent runs
    op.execute(
        text(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_open_recon_discrepancy "
            "ON reconciliation_discrepancies (provider_reference, discrepancy_type) "
            "WHERE resolution_status = 'OPEN'"
        )
    )

    # 5. Install updated triggers (header-to-leg amount reconciliation + wallet_balances ownership)
    for stmt in PG_INVARIANT_STATEMENTS:
        op.execute(text(stmt))


def downgrade() -> None:
    op.execute(text("DROP TRIGGER IF EXISTS trg_verify_wb_ownership ON wallet_balances"))
    op.execute(text("DROP FUNCTION IF EXISTS fn_verify_wb_ownership()"))
    op.execute(text("DROP INDEX IF EXISTS uq_open_recon_discrepancy"))
    op.execute(text("DROP INDEX IF EXISTS uq_open_dispute_per_tx"))
    op.execute(text("ALTER TABLE wallet_balances DROP CONSTRAINT IF EXISTS fk_wb_account_currency"))
    op.execute(text("ALTER TABLE ledger_accounts DROP CONSTRAINT IF EXISTS uq_ledger_account_id_currency"))
    op.execute(
        text(
            "ALTER TABLE user_credentials "
            "ALTER COLUMN mfa_secret TYPE VARCHAR(64) USING LEFT(mfa_secret, 64)"
        )
    )

    # Restore pre-0004 balanced ledger entry trigger without header reconciliation
    op.execute(
        text(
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
            """
        )
    )
