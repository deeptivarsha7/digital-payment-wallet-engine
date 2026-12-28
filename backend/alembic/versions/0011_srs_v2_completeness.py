"""SRS v2.0 completeness: RISK_OFFICER/APPROVER roles, expanded Maker-Checker actions, and dispute evidence.

Revision ID: 0011_srs_v2_completeness
Revises: 0010_complete_srs_platform
Create Date: 2026-12-28 13:00:00.000000+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy import text
from sqlalchemy.dialects import postgresql

from alembic import op
from nexora.core.db_roles import RUNTIME_ROLE_PRIVILEGE_STATEMENTS

revision: str = "0011_srs_v2_completeness"
down_revision: str | tuple[str, ...] | None = "0010_complete_srs_platform"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint("chk_users_role", "users", type_="check")
    op.create_check_constraint(
        "chk_users_role",
        "users",
        "role IN ('CUSTOMER','MERCHANT','SUPPORT_AGENT','RISK_OFFICER','FINANCE_OPERATOR','APPROVER','ADMIN','SUPER_ADMIN')",
    )

    op.drop_constraint("chk_admin_approval_action", "admin_approval_requests", type_="check")
    op.create_check_constraint(
        "chk_admin_approval_action",
        "admin_approval_requests",
        "action IN ('TRANSACTION_REVERSE','HIGH_VALUE_REFUND','WALLET_LIMITS_UPDATE','ROLE_CHANGE','MANUAL_ADJUSTMENT','WALLET_UNFREEZE','FEE_POLICY_UPDATE','CONFIG_ROLLBACK','PROVIDER_SECRET_ROTATE')",
    )

    op.add_column(
        "disputes",
        sa.Column(
            "evidence_items",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
    )

    for role_stmt in RUNTIME_ROLE_PRIVILEGE_STATEMENTS:
        op.execute(text(role_stmt))


def downgrade() -> None:
    op.drop_column("disputes", "evidence_items")

    op.drop_constraint("chk_admin_approval_action", "admin_approval_requests", type_="check")
    op.create_check_constraint(
        "chk_admin_approval_action",
        "admin_approval_requests",
        "action IN ('TRANSACTION_REVERSE','WALLET_LIMITS_UPDATE','ROLE_CHANGE','MANUAL_ADJUSTMENT','WALLET_UNFREEZE','FEE_POLICY_UPDATE','CONFIG_ROLLBACK')",
    )

    op.drop_constraint("chk_users_role", "users", type_="check")
    op.create_check_constraint(
        "chk_users_role",
        "users",
        "role IN ('CUSTOMER','MERCHANT','SUPPORT_AGENT','FINANCE_OPERATOR','ADMIN','SUPER_ADMIN')",
    )
