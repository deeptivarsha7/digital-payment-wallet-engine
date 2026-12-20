"""Initial Nexora Wallet schema with double-entry ledger triggers.

Revision ID: 0001_initial_nexora
Revises:
Create Date: 2026-11-26
"""
from collections.abc import Sequence

from sqlalchemy import text

import nexora.models  # noqa: F401
from alembic import op
from nexora.core.database import Base
from nexora.core.db_triggers import PG_DROP_INVARIANT_STATEMENTS, PG_INVARIANT_STATEMENTS

revision: str = "0001_initial_nexora"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    Base.metadata.create_all(bind=bind)
    for stmt in PG_INVARIANT_STATEMENTS:
        op.execute(text(stmt))


def downgrade() -> None:
    bind = op.get_bind()
    for stmt in PG_DROP_INVARIANT_STATEMENTS:
        op.execute(text(stmt))
    Base.metadata.drop_all(bind=bind)
