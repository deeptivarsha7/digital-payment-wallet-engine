"""Real-world wallet enhancements: pay handles, PIN lockout/preference, default bank/card, bill split groups, and autopay failure tracking.

Revision ID: 0007_real_world_wallet_features
Revises: 0006_flagship_fx_contacts
Create Date: 2026-12-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy import text
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0007_real_world_wallet_features"
down_revision: str | Sequence[str] | None = "0006_flagship_fx_contacts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. User pay handles (@username style payment identifier)
    op.add_column("users", sa.Column("pay_handle", sa.String(length=40), nullable=True))
    op.create_check_constraint(
        "chk_users_pay_handle_format",
        "users",
        "pay_handle IS NULL OR pay_handle ~ '^[a-z0-9][a-z0-9._-]{2,35}$'",
    )
    op.create_index(
        "uq_users_pay_handle_lower",
        "users",
        [sa.text("lower(pay_handle)")],
        unique=True,
        postgresql_where=sa.text("pay_handle IS NOT NULL"),
    )

    # 2. Transaction PIN lockout & payment security preference
    op.add_column(
        "user_credentials",
        sa.Column("pin_failed_attempts", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "user_credentials",
        sa.Column("pin_locked_until", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "user_credentials",
        sa.Column("require_pin_on_payments", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.create_check_constraint(
        "chk_user_cred_pin_failed_non_neg",
        "user_credentials",
        "pin_failed_attempts >= 0",
    )

    # 3. Linked bank/card default selection
    op.add_column(
        "payment_methods",
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.create_index("idx_payment_methods_user_default", "payment_methods", ["user_id", "is_default"], unique=False)
    op.create_index(
        "uq_payment_method_default_per_user",
        "payment_methods",
        ["user_id"],
        unique=True,
        postgresql_where=sa.text("is_default = true"),
    )

    # 4. Payment request split group linking (Bill Split)
    op.add_column(
        "payment_requests",
        sa.Column("split_group_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_index(
        "idx_pr_split_group",
        "payment_requests",
        ["split_group_id"],
        unique=False,
        postgresql_where=sa.text("split_group_id IS NOT NULL"),
    )

    # 5. Recurring autopay consecutive failure counter for auto-pause resilience
    op.add_column(
        "recurring_payments",
        sa.Column("consecutive_failures", sa.Integer(), nullable=False, server_default="0"),
    )
    op.execute(text("ALTER TABLE recurring_payments ADD CONSTRAINT chk_recurring_fail_non_neg CHECK (consecutive_failures >= 0)"))


def downgrade() -> None:
    op.execute(text("ALTER TABLE recurring_payments DROP CONSTRAINT IF EXISTS chk_recurring_fail_non_neg"))
    op.drop_column("recurring_payments", "consecutive_failures")

    op.drop_index("idx_pr_split_group", table_name="payment_requests")
    op.drop_column("payment_requests", "split_group_id")

    op.drop_index("uq_payment_method_default_per_user", table_name="payment_methods")
    op.drop_index("idx_payment_methods_user_default", table_name="payment_methods")
    op.drop_column("payment_methods", "is_default")

    op.drop_constraint("chk_user_cred_pin_failed_non_neg", "user_credentials", type_="check")
    op.drop_column("user_credentials", "require_pin_on_payments")
    op.drop_column("user_credentials", "pin_locked_until")
    op.drop_column("user_credentials", "pin_failed_attempts")

    op.drop_index("uq_users_pay_handle_lower", table_name="users")
    op.drop_constraint("chk_users_pay_handle_format", "users", type_="check")
    op.drop_column("users", "pay_handle")
