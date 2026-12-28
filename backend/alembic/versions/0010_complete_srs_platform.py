"""Complete SRS platform capabilities: payment intents, versioned fee policies, support desk, notification preferences, recon checkpoints, worker heartbeats, and REVIEW wallet status.

Revision ID: 0010_complete_srs_platform
Revises: 0009_projection_write_guard
Create Date: 2026-12-27
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy import text
from sqlalchemy.dialects import postgresql

from alembic import op
from nexora.core.db_roles import RUNTIME_ROLE_PRIVILEGE_STATEMENTS
from nexora.core.db_triggers import PG_INVARIANT_STATEMENTS

revision: str = "0010_complete_srs_platform"
down_revision: str | Sequence[str] | None = "0009_projection_write_guard"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. Add REVIEW to wallets.status and expand admin_approval_requests allowed actions
    op.drop_constraint("chk_wallets_status", "wallets", type_="check")
    op.create_check_constraint(
        "chk_wallets_status",
        "wallets",
        "status IN ('ACTIVE','FROZEN','REVIEW','SUSPENDED','CLOSED')",
    )

    op.drop_constraint("chk_admin_approval_action", "admin_approval_requests", type_="check")
    op.create_check_constraint(
        "chk_admin_approval_action",
        "admin_approval_requests",
        "action IN ('TRANSACTION_REVERSE','WALLET_LIMITS_UPDATE','ROLE_CHANGE','MANUAL_ADJUSTMENT','WALLET_UNFREEZE','FEE_POLICY_UPDATE','CONFIG_ROLLBACK')",
    )

    # 2. Versioned fee_policies table
    op.create_table(
        "fee_policies",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("policy_version", sa.Integer(), nullable=False),
        sa.Column("operation_type", sa.String(length=32), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("flat_fee_minor", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("fee_bps", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("min_fee_minor", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("max_fee_minor", sa.BigInteger(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("description", sa.String(length=255), nullable=False),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("policy_version >= 1", name="chk_fee_policy_version_pos"),
        sa.CheckConstraint(
            "operation_type IN ('MERCHANT_PAYMENT','WITHDRAWAL','FX_SELL','TRANSFER')",
            name="chk_fee_policy_operation",
        ),
        sa.CheckConstraint(
            "currency IN ('INR','USD','EUR','GBP','SGD','AED','JPY','BHD')",
            name="chk_fee_policy_currency",
        ),
        sa.CheckConstraint("flat_fee_minor >= 0", name="chk_fee_policy_flat_non_neg"),
        sa.CheckConstraint("fee_bps >= 0 AND fee_bps <= 2500", name="chk_fee_policy_bps_bounds"),
        sa.CheckConstraint("min_fee_minor >= 0", name="chk_fee_policy_min_non_neg"),
        sa.CheckConstraint(
            "max_fee_minor IS NULL OR max_fee_minor >= min_fee_minor",
            name="chk_fee_policy_max_ge_min",
        ),
    )
    op.execute(
        text(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_active_fee_policy_op_curr "
            "ON fee_policies (operation_type, currency) WHERE is_active = true"
        )
    )

    # 3. Merchant webhook rotation columns + two-step payment_intents table
    op.add_column("merchants", sa.Column("webhook_secret_hash", sa.String(length=64), nullable=True))
    op.add_column(
        "merchants",
        sa.Column("webhook_key_version", sa.Integer(), nullable=False, server_default="1"),
    )

    op.create_table(
        "payment_intents",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("reference", sa.String(length=64), nullable=False),
        sa.Column("merchant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("merchant_wallet_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("customer_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("customer_wallet_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("hold_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("authorization_transaction_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("capture_transaction_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("fee_minor", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("fee_policy_version", sa.Integer(), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("order_reference", sa.String(length=120), nullable=True),
        sa.Column("description", sa.String(length=255), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("authorized_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["merchant_id"], ["merchants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["merchant_wallet_id"], ["wallets.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["customer_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["customer_wallet_id"], ["wallets.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["hold_id"], ["transaction_holds.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["authorization_transaction_id"], ["ledger_transactions.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["capture_transaction_id"], ["ledger_transactions.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("reference"),
        sa.CheckConstraint("amount_minor > 0 AND amount_minor <= 100000000000000", name="chk_pi_amount_bounds"),
        sa.CheckConstraint("fee_minor >= 0", name="chk_pi_fee_non_neg"),
        sa.CheckConstraint(
            "currency IN ('INR','USD','EUR','GBP','SGD','AED','JPY','BHD')",
            name="chk_pi_currency_supported",
        ),
        sa.CheckConstraint(
            "status IN ('CREATED','AUTHORIZED','CAPTURED','CANCELLED','EXPIRED')",
            name="chk_pi_status",
        ),
    )
    op.create_index("idx_pi_merchant_status", "payment_intents", ["merchant_id", "status", "created_at"], unique=False)

    # 4. Customer support cases and notes
    op.create_table(
        "support_cases",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("reference", sa.String(length=48), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("transaction_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("subject", sa.String(length=160), nullable=False),
        sa.Column("category", sa.String(length=48), nullable=False),
        sa.Column("priority", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("assigned_to_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["transaction_id"], ["ledger_transactions.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["assigned_to_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("reference"),
        sa.CheckConstraint(
            "status IN ('OPEN','IN_PROGRESS','WAITING_CUSTOMER','RESOLVED','CLOSED')",
            name="chk_support_case_status",
        ),
        sa.CheckConstraint(
            "priority IN ('LOW','NORMAL','HIGH','URGENT')",
            name="chk_support_case_priority",
        ),
    )
    op.create_index("idx_support_cases_user_created", "support_cases", ["user_id", "created_at"], unique=False)
    op.create_index("idx_support_cases_status_created", "support_cases", ["status", "created_at"], unique=False)

    op.create_table(
        "support_case_notes",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("case_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("author_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("author_role", sa.String(length=32), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("is_internal", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["case_id"], ["support_cases.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["author_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_support_case_notes_case_created", "support_case_notes", ["case_id", "created_at"], unique=False)

    # 5. Notification preferences
    op.create_table(
        "notification_preferences",
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("in_app_enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("email_enabled", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("sms_enabled", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("security_alerts_only", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id"),
    )

    # 6. Reconciliation assignments, severity & checkpoints
    op.add_column("reconciliation_discrepancies", sa.Column("assigned_to_user_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.add_column(
        "reconciliation_discrepancies",
        sa.Column("severity", sa.String(length=16), nullable=False, server_default="MEDIUM"),
    )
    op.create_foreign_key(
        "fk_recon_discrepancy_assignee",
        "reconciliation_discrepancies",
        "users",
        ["assigned_to_user_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_check_constraint(
        "chk_recon_severity",
        "reconciliation_discrepancies",
        "severity IN ('LOW','MEDIUM','HIGH','CRITICAL')",
    )

    op.create_table(
        "reconciliation_checkpoints",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("provider_name", sa.String(length=64), nullable=False),
        sa.Column("last_window_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_provider_ref", sa.String(length=128), nullable=True),
        sa.Column("last_run_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["last_run_id"], ["reconciliation_runs.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("provider_name"),
    )

    # 7. Risk policy versioning columns + durable worker heartbeats
    op.add_column(
        "risk_assessments",
        sa.Column("rule_version", sa.String(length=32), nullable=False, server_default="risk-v1"),
    )
    op.add_column(
        "risk_assessments",
        sa.Column("limit_policy_version", sa.Integer(), nullable=False, server_default="1"),
    )

    op.create_table(
        "worker_heartbeats",
        sa.Column("worker_name", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("last_heartbeat_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.String(length=500), nullable=True),
        sa.Column("processed_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("queue_depth", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("metadata_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("worker_name"),
        sa.CheckConstraint("status IN ('STARTING','HEALTHY','DEGRADED','STOPPED')", name="chk_worker_hb_status"),
    )

    # 8. Update posting batch phase trigger & least-privilege grants across new tables
    for stmt in PG_INVARIANT_STATEMENTS:
        op.execute(text(stmt))
    for role_stmt in RUNTIME_ROLE_PRIVILEGE_STATEMENTS:
        op.execute(text(role_stmt))


def downgrade() -> None:
    op.drop_table("worker_heartbeats")
    op.drop_column("risk_assessments", "limit_policy_version")
    op.drop_column("risk_assessments", "rule_version")
    op.drop_table("reconciliation_checkpoints")
    op.drop_constraint("chk_recon_severity", "reconciliation_discrepancies", type_="check")
    op.drop_constraint("fk_recon_discrepancy_assignee", "reconciliation_discrepancies", type_="foreignkey")
    op.drop_column("reconciliation_discrepancies", "severity")
    op.drop_column("reconciliation_discrepancies", "assigned_to_user_id")
    op.drop_table("notification_preferences")
    op.drop_index("idx_support_case_notes_case_created", table_name="support_case_notes")
    op.drop_table("support_case_notes")
    op.drop_index("idx_support_cases_status_created", table_name="support_cases")
    op.drop_index("idx_support_cases_user_created", table_name="support_cases")
    op.drop_table("support_cases")
    op.drop_index("idx_pi_merchant_status", table_name="payment_intents")
    op.drop_table("payment_intents")
    op.drop_column("merchants", "webhook_key_version")
    op.drop_column("merchants", "webhook_secret_hash")
    op.execute(text("DROP INDEX IF EXISTS uq_active_fee_policy_op_curr"))
    op.drop_table("fee_policies")
    op.drop_constraint("chk_admin_approval_action", "admin_approval_requests", type_="check")
    op.create_check_constraint(
        "chk_admin_approval_action",
        "admin_approval_requests",
        "action IN ('TRANSACTION_REVERSE','WALLET_LIMITS_UPDATE','ROLE_CHANGE')",
    )
    op.drop_constraint("chk_wallets_status", "wallets", type_="check")
    op.create_check_constraint(
        "chk_wallets_status",
        "wallets",
        "status IN ('ACTIVE','FROZEN','SUSPENDED','CLOSED')",
    )
