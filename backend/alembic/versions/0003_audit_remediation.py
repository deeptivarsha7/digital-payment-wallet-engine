"""Audit remediation: limits lock schema, idempotency category, outbox leases, webhook tracking, and DB bounds.

Revision ID: 0003_audit_remediation
Revises: 0002_hardening_invariants
Create Date: 2026-12-20
"""

from collections.abc import Sequence

from sqlalchemy import text

from alembic import op

revision: str = "0003_audit_remediation"
down_revision: str | Sequence[str] | None = "0002_hardening_invariants"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. Idempotency category & expiry index
    op.execute(
        text(
            "ALTER TABLE idempotency_records "
            "ADD COLUMN IF NOT EXISTS operation_category VARCHAR(20) NOT NULL DEFAULT 'FINANCIAL'"
        )
    )
    op.execute(
        text(
            "DO $$ BEGIN "
            "IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'chk_idempotency_category') THEN "
            "ALTER TABLE idempotency_records ADD CONSTRAINT chk_idempotency_category "
            "CHECK (operation_category IN ('FINANCIAL','STANDARD')); "
            "END IF; "
            "END $$;"
        )
    )
    op.execute(
        text(
            "CREATE INDEX IF NOT EXISTS idx_idempotency_expiry "
            "ON idempotency_records (status, expires_at)"
        )
    )

    # 2. Outbox lease & event versioning columns
    op.execute(
        text(
            "ALTER TABLE outbox_events "
            "ADD COLUMN IF NOT EXISTS event_version INTEGER NOT NULL DEFAULT 1, "
            "ADD COLUMN IF NOT EXISTS locked_by VARCHAR(64), "
            "ADD COLUMN IF NOT EXISTS lease_expires_at TIMESTAMPTZ"
        )
    )
    op.execute(text("ALTER TABLE outbox_events DROP CONSTRAINT IF EXISTS chk_outbox_status"))
    op.execute(
        text(
            "ALTER TABLE outbox_events ADD CONSTRAINT chk_outbox_status "
            "CHECK (status IN ('PENDING','PROCESSING','RETRYING','PUBLISHED','POISON'))"
        )
    )
    op.execute(
        text(
            "CREATE INDEX IF NOT EXISTS idx_outbox_lease "
            "ON outbox_events (status, lease_expires_at)"
        )
    )

    # 3. Webhook provider identity & delivery attempt tracking
    op.execute(
        text(
            "ALTER TABLE webhook_events "
            "ADD COLUMN IF NOT EXISTS provider_name VARCHAR(48) NOT NULL DEFAULT 'NEXAPAY_SIM_GATEWAY', "
            "ADD COLUMN IF NOT EXISTS operation_type VARCHAR(24), "
            "ADD COLUMN IF NOT EXISTS delivery_attempts INTEGER NOT NULL DEFAULT 1, "
            "ADD COLUMN IF NOT EXISTS last_error_at TIMESTAMPTZ"
        )
    )

    # 4. Explicit overflow upper bounds & supported currency constraints at PostgreSQL layer
    constraint_sql = [
        ("ledger_transactions", "chk_tx_amount_bounds", "CHECK (amount_minor > 0 AND amount_minor <= 100000000000000)"),
        ("ledger_transactions", "chk_tx_refunded_bounds", "CHECK (refunded_amount_minor >= 0 AND refunded_amount_minor <= amount_minor)"),
        ("ledger_transactions", "chk_tx_currency_supported", "CHECK (currency IN ('INR','USD','EUR','GBP','SGD','AED','JPY','BHD'))"),
        ("ledger_entries", "chk_ledger_entry_amount_bounds", "CHECK (amount_minor > 0 AND amount_minor <= 100000000000000)"),
        ("ledger_entries", "chk_ledger_entry_currency_supported", "CHECK (currency IN ('INR','USD','EUR','GBP','SGD','AED','JPY','BHD'))"),
        ("wallets", "chk_wallets_currency_supported", "CHECK (currency IN ('INR','USD','EUR','GBP','SGD','AED','JPY','BHD'))"),
        ("transaction_holds", "chk_hold_amount_bounds", "CHECK (amount_minor > 0 AND amount_minor <= 100000000000000)"),
        ("transaction_holds", "chk_hold_currency_supported", "CHECK (currency IN ('INR','USD','EUR','GBP','SGD','AED','JPY','BHD'))"),
        ("ledger_accounts", "chk_ledger_acct_currency_supported", "CHECK (currency IN ('INR','USD','EUR','GBP','SGD','AED','JPY','BHD'))"),
        ("wallet_balances", "chk_wallet_bal_currency_supported", "CHECK (currency IN ('INR','USD','EUR','GBP','SGD','AED','JPY','BHD'))"),
    ]
    for tbl, cname, check_expr in constraint_sql:
        op.execute(
            text(
                f"DO $$ BEGIN "
                f"IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = '{cname}') THEN "
                f"ALTER TABLE {tbl} ADD CONSTRAINT {cname} {check_expr}; "
                f"END IF; "
                f"END $$;"
            )
        )

    # 5. Freeze 0003 BEFORE TRUNCATE triggers & PUBLIC DDL revocations inline
    for stmt in (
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
        "DROP TRIGGER IF EXISTS trg_no_truncate_audit_logs ON audit_logs;",
        """
        CREATE TRIGGER trg_no_truncate_audit_logs
        BEFORE TRUNCATE ON audit_logs
        FOR EACH STATEMENT
        EXECUTE FUNCTION fn_forbid_truncate();
        """,
        "REVOKE UPDATE, DELETE, TRUNCATE ON ledger_entries, audit_logs FROM PUBLIC;",
    ):
        op.execute(text(stmt))


def downgrade() -> None:
    op.execute(text("DROP TRIGGER IF EXISTS trg_no_truncate_audit_logs ON audit_logs"))
    op.execute(text("DROP TRIGGER IF EXISTS trg_no_truncate_ledger_entries ON ledger_entries"))
    op.execute(text("DROP FUNCTION IF EXISTS fn_forbid_truncate()"))

    for tbl, cname in [
        ("wallet_balances", "chk_wallet_bal_currency_supported"),
        ("ledger_accounts", "chk_ledger_acct_currency_supported"),
        ("transaction_holds", "chk_hold_currency_supported"),
        ("transaction_holds", "chk_hold_amount_bounds"),
        ("wallets", "chk_wallets_currency_supported"),
        ("ledger_entries", "chk_ledger_entry_currency_supported"),
        ("ledger_entries", "chk_ledger_entry_amount_bounds"),
        ("ledger_transactions", "chk_tx_currency_supported"),
        ("ledger_transactions", "chk_tx_refunded_bounds"),
        ("ledger_transactions", "chk_tx_amount_bounds"),
    ]:
        op.execute(text(f"ALTER TABLE {tbl} DROP CONSTRAINT IF EXISTS {cname}"))

    op.execute(text("ALTER TABLE webhook_events DROP COLUMN IF EXISTS last_error_at"))
    op.execute(text("ALTER TABLE webhook_events DROP COLUMN IF EXISTS delivery_attempts"))
    op.execute(text("ALTER TABLE webhook_events DROP COLUMN IF EXISTS operation_type"))
    op.execute(text("ALTER TABLE webhook_events DROP COLUMN IF EXISTS provider_name"))

    op.execute(text("DROP INDEX IF EXISTS idx_outbox_lease"))
    op.execute(text("ALTER TABLE outbox_events DROP CONSTRAINT IF EXISTS chk_outbox_status"))
    op.execute(
        text(
            "ALTER TABLE outbox_events ADD CONSTRAINT chk_outbox_status "
            "CHECK (status IN ('PENDING','RETRYING','PUBLISHED','POISON'))"
        )
    )
    op.execute(text("ALTER TABLE outbox_events DROP COLUMN IF EXISTS lease_expires_at"))
    op.execute(text("ALTER TABLE outbox_events DROP COLUMN IF EXISTS locked_by"))
    op.execute(text("ALTER TABLE outbox_events DROP COLUMN IF EXISTS event_version"))

    op.execute(text("DROP INDEX IF EXISTS idx_idempotency_expiry"))
    op.execute(text("ALTER TABLE idempotency_records DROP CONSTRAINT IF EXISTS chk_idempotency_category"))
    op.execute(text("ALTER TABLE idempotency_records DROP COLUMN IF EXISTS operation_category"))
