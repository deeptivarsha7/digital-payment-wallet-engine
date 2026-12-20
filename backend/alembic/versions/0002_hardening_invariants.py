"""Harden accounting normal balance model, reconciliation details, and posted-tx triggers.

Revision ID: 0002_hardening_invariants
Revises: 0001_initial_nexora
Create Date: 2026-12-20
"""
from collections.abc import Sequence

from sqlalchemy import text

from alembic import op
from nexora.core.db_triggers import PG_INVARIANT_STATEMENTS

revision: str = "0002_hardening_invariants"
down_revision: str | Sequence[str] | None = "0001_initial_nexora"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        text(
            "ALTER TABLE ledger_accounts "
            "ADD COLUMN IF NOT EXISTS accounting_category VARCHAR(20) NOT NULL DEFAULT 'LIABILITY', "
            "ADD COLUMN IF NOT EXISTS normal_balance VARCHAR(10) NOT NULL DEFAULT 'CREDIT'"
        )
    )
    op.execute(
        text(
            "UPDATE ledger_accounts "
            "SET accounting_category = CASE "
            "  WHEN account_type IN ('SYSTEM_EXTERNAL_FUNDING','SYSTEM_EXTERNAL_WITHDRAWAL','SYSTEM_SETTLEMENT_CLEARING') THEN 'ASSET' "
            "  WHEN account_type = 'SYSTEM_FEE_REVENUE' THEN 'REVENUE' "
            "  WHEN account_type = 'SYSTEM_ADJUSTMENT' THEN 'EQUITY' "
            "  ELSE 'LIABILITY' END, "
            "normal_balance = CASE "
            "  WHEN account_type IN ('SYSTEM_EXTERNAL_FUNDING','SYSTEM_EXTERNAL_WITHDRAWAL','SYSTEM_SETTLEMENT_CLEARING') THEN 'DEBIT' "
            "  ELSE 'CREDIT' END"
        )
    )
    op.execute(
        text(
            "UPDATE wallet_balances wb "
            "SET balance_minor = CASE "
            "  WHEN la.normal_balance = 'DEBIT' THEN ("
            "    SELECT COALESCE(SUM(CASE WHEN le.entry_type = 'DEBIT' THEN le.amount_minor ELSE -le.amount_minor END), 0) "
            "    FROM ledger_entries le WHERE le.account_id = wb.account_id"
            "  ) "
            "  ELSE ("
            "    SELECT COALESCE(SUM(CASE WHEN le.entry_type = 'CREDIT' THEN le.amount_minor ELSE -le.amount_minor END), 0) "
            "    FROM ledger_entries le WHERE le.account_id = wb.account_id"
            "  ) END "
            "FROM ledger_accounts la "
            "WHERE wb.account_id = la.id"
        )
    )
    op.execute(
        text(
            "DO $$ BEGIN "
            "IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'chk_ledger_accounting_category') THEN "
            "ALTER TABLE ledger_accounts ADD CONSTRAINT chk_ledger_accounting_category "
            "CHECK (accounting_category IN ('ASSET','LIABILITY','REVENUE','EQUITY')); "
            "END IF; "
            "IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'chk_ledger_normal_balance') THEN "
            "ALTER TABLE ledger_accounts ADD CONSTRAINT chk_ledger_normal_balance "
            "CHECK (normal_balance IN ('DEBIT','CREDIT')); "
            "END IF; "
            "END $$;"
        )
    )
    op.execute(
        text(
            "ALTER TABLE reconciliation_runs "
            "ADD COLUMN IF NOT EXISTS details_json JSONB NOT NULL DEFAULT '{}'::jsonb"
        )
    )
    for stmt in PG_INVARIANT_STATEMENTS:
        op.execute(text(stmt))


def downgrade() -> None:
    op.execute(text("ALTER TABLE reconciliation_runs DROP COLUMN IF EXISTS details_json"))
    op.execute(text("ALTER TABLE ledger_accounts DROP CONSTRAINT IF EXISTS chk_ledger_normal_balance"))
    op.execute(text("ALTER TABLE ledger_accounts DROP CONSTRAINT IF EXISTS chk_ledger_accounting_category"))
    op.execute(text("ALTER TABLE ledger_accounts DROP COLUMN IF EXISTS normal_balance"))
    op.execute(text("ALTER TABLE ledger_accounts DROP COLUMN IF EXISTS accounting_category"))
