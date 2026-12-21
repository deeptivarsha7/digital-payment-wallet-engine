"""Enforce ledger-derived wallet_balances projection ownership, write restrictions, and trusted posting functions.

Revision ID: 0009_projection_write_guard
Revises: 0008_p0_p1_production_hardening
Create Date: 2026-12-21
"""

from collections.abc import Sequence

from sqlalchemy import text

from alembic import op
from nexora.core.db_roles import RUNTIME_ROLE_PRIVILEGE_STATEMENTS
from nexora.core.db_triggers import PG_INVARIANT_STATEMENTS

revision: str = "0009_projection_write_guard"
down_revision: str | Sequence[str] | None = "0008_p0_p1_production_hardening"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Apply latest projection protection functions, ledger-parity triggers, and runtime role boundaries
    for stmt in PG_INVARIANT_STATEMENTS:
        op.execute(text(stmt))
    for role_stmt in RUNTIME_ROLE_PRIVILEGE_STATEMENTS:
        op.execute(text(role_stmt))


def downgrade() -> None:
    op.execute(text("DROP FUNCTION IF EXISTS fn_lock_and_read_wallet_balances(UUID[])"))
    op.execute(text("DROP FUNCTION IF EXISTS fn_apply_wallet_balance_projection(UUID, BIGINT, BIGINT, TIMESTAMPTZ)"))
    op.execute(text("DROP FUNCTION IF EXISTS fn_init_wallet_balance_projection(UUID, UUID, VARCHAR)"))
    op.execute(text("DROP TRIGGER IF EXISTS trg_verify_wb_matches_ledger ON wallet_balances"))
    op.execute(text("DROP FUNCTION IF EXISTS fn_verify_wb_matches_ledger()"))
    op.execute(text("DROP TRIGGER IF EXISTS trg_no_truncate_wallet_balances ON wallet_balances"))
    op.execute(text("DROP TRIGGER IF EXISTS trg_protect_wallet_balances_projection ON wallet_balances"))
    op.execute(text("DROP FUNCTION IF EXISTS fn_protect_wallet_balances_projection()"))
    op.execute(
        text(
            "DO $$ BEGIN "
            "IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nexora_app') AND "
            "EXISTS (SELECT 1 FROM pg_class WHERE relname = 'wallet_balances') THEN "
            "EXECUTE 'GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE wallet_balances TO nexora_app'; "
            "END IF; END $$;"
        )
    )
