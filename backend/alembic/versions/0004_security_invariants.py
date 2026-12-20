"""Security & financial invariant hardening: MFA column sizing, composite FK, partial unique indexes, and frozen 0004 triggers.

Revision ID: 0004_security_invariants
Revises: 0003_audit_remediation
Create Date: 2026-12-20
"""

from collections.abc import Sequence

from sqlalchemy import text

from alembic import op

revision: str = "0004_security_invariants"
down_revision: str | Sequence[str] | None = "0003_audit_remediation"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_FROZEN_0004_TRIGGERS: tuple[str, ...] = (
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
)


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
            "FOREIGN KEY (account_id, currency) REFERENCES ledger_accounts (id, currency) ON DELETE RESTRICT; "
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

    # 5. Frozen 0004 ownership trigger
    for stmt in _FROZEN_0004_TRIGGERS:
        op.execute(text(stmt))


def downgrade() -> None:
    op.execute(text("DROP TRIGGER IF EXISTS trg_verify_wb_ownership ON wallet_balances"))
    op.execute(text("DROP FUNCTION IF EXISTS fn_verify_wb_ownership()"))
    op.execute(text("DROP INDEX IF EXISTS uq_open_recon_discrepancy"))
    op.execute(text("DROP INDEX IF EXISTS uq_open_dispute_per_tx"))
    op.execute(text("ALTER TABLE wallet_balances DROP CONSTRAINT IF EXISTS fk_wb_account_currency"))
    op.execute(text("ALTER TABLE ledger_accounts DROP CONSTRAINT IF EXISTS uq_ledger_account_id_currency"))
    # Preserve mfa_secret at VARCHAR(256) on downgrade to prevent truncating existing encrypted Fernet credentials.
