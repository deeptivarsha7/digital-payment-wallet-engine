"""P0/P1 production hardening: KYC tiers, explicit wallet frozen_by, MFA recovery & OTP locks, atomic limits usage, provider-scoped webhooks, and maker-checker admin approvals.

Revision ID: 0008_p0_p1_production_hardening
Revises: 0007_real_world_wallet_features
Create Date: 2026-12-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy import text
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0008_p0_p1_production_hardening"
down_revision: str | Sequence[str] | None = "0007_real_world_wallet_features"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. KYC tier tracking on users
    op.add_column(
        "users",
        sa.Column("kyc_tier", sa.String(length=16), nullable=False, server_default="BASIC"),
    )
    op.create_check_constraint(
        "chk_users_kyc_tier",
        "users",
        "kyc_tier IN ('BASIC','VERIFIED','FULL')",
    )

    # 2. Explicit frozen_by attribution on wallets (replaces reason-substring inspection)
    op.add_column("wallets", sa.Column("frozen_by", sa.String(length=16), nullable=True))
    op.create_check_constraint(
        "chk_wallets_frozen_by",
        "wallets",
        "frozen_by IS NULL OR frozen_by IN ('OWNER','ADMIN','SYSTEM')",
    )
    op.execute(
        text(
            "UPDATE wallets SET frozen_by = CASE "
            "WHEN status = 'SUSPENDED' THEN 'ADMIN' "
            "WHEN status = 'FROZEN' AND frozen_reason ILIKE '%admin%' THEN 'ADMIN' "
            "WHEN status = 'FROZEN' THEN 'OWNER' "
            "ELSE NULL END"
        )
    )

    # 3. MFA recovery codes, TOTP replay protection step, and OTP verification attempt limits
    op.add_column(
        "user_credentials",
        sa.Column(
            "mfa_recovery_hashes",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=text("'[]'::jsonb"),
        ),
    )
    op.add_column(
        "user_credentials",
        sa.Column("last_totp_step", sa.BigInteger(), nullable=True),
    )
    op.add_column(
        "user_credentials",
        sa.Column("otp_failed_attempts", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_check_constraint(
        "chk_user_cred_otp_failed_non_neg",
        "user_credentials",
        "otp_failed_attempts >= 0",
    )

    # 4. Atomic daily/monthly usage counters & timezone period keys on locked limit rows
    op.add_column(
        "transaction_limits",
        sa.Column("daily_spent_minor", sa.BigInteger(), nullable=False, server_default="0"),
    )
    op.add_column(
        "transaction_limits",
        sa.Column("monthly_spent_minor", sa.BigInteger(), nullable=False, server_default="0"),
    )
    op.add_column(
        "transaction_limits",
        sa.Column("usage_day_key", sa.String(length=10), nullable=True),
    )
    op.add_column(
        "transaction_limits",
        sa.Column("usage_month_key", sa.String(length=7), nullable=True),
    )
    op.create_check_constraint(
        "chk_limit_daily_spent_non_neg",
        "transaction_limits",
        "daily_spent_minor >= 0",
    )
    op.create_check_constraint(
        "chk_limit_monthly_spent_non_neg",
        "transaction_limits",
        "monthly_spent_minor >= 0",
    )

    # 5. Scope webhook idempotency uniqueness to (provider_name, provider_event_id)
    op.execute(text("ALTER TABLE webhook_events DROP CONSTRAINT IF EXISTS webhook_events_provider_event_id_key"))
    op.create_unique_constraint(
        "uq_webhook_events_provider_event",
        "webhook_events",
        ["provider_name", "provider_event_id"],
    )

    # 6. Dual-control maker-checker admin approval queue
    op.create_table(
        "admin_approval_requests",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("action", sa.String(length=48), nullable=False),
        sa.Column("target_type", sa.String(length=32), nullable=False),
        sa.Column("target_id", sa.String(length=128), nullable=False),
        sa.Column("payload_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("reason", sa.String(length=255), nullable=False),
        sa.Column("requested_by_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("approved_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="PENDING"),
        sa.Column("decision_note", sa.String(length=255), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["requested_by_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["approved_by_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(
            "action IN ('TRANSACTION_REVERSE','WALLET_LIMITS_UPDATE','ROLE_CHANGE')",
            name="chk_admin_approval_action",
        ),
        sa.CheckConstraint(
            "status IN ('PENDING','EXECUTED','REJECTED','EXPIRED')",
            name="chk_admin_approval_status",
        ),
        sa.CheckConstraint(
            "approved_by_user_id IS NULL OR requested_by_user_id <> approved_by_user_id",
            name="chk_admin_approval_distinct_checker",
        ),
    )
    op.create_index(
        "idx_admin_approvals_status_created",
        "admin_approval_requests",
        ["status", "created_at"],
        unique=False,
    )

    # 7. Ensure least-privilege runtime DB roles receive grants for new table
    op.execute(
        text(
            """
            DO $$
            BEGIN
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nexora_app') THEN
                    EXECUTE 'GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE admin_approval_requests TO nexora_app';
                END IF;
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nexora_readonly') THEN
                    EXECUTE 'GRANT SELECT ON TABLE admin_approval_requests TO nexora_readonly';
                END IF;
            END $$;
            """
        )
    )


def downgrade() -> None:
    op.drop_index("idx_admin_approvals_status_created", table_name="admin_approval_requests")
    op.drop_table("admin_approval_requests")

    op.drop_constraint("uq_webhook_events_provider_event", "webhook_events", type_="unique")
    op.execute(
        text(
            "ALTER TABLE webhook_events "
            "ADD CONSTRAINT webhook_events_provider_event_id_key UNIQUE (provider_event_id)"
        )
    )

    op.drop_constraint("chk_limit_monthly_spent_non_neg", "transaction_limits", type_="check")
    op.drop_constraint("chk_limit_daily_spent_non_neg", "transaction_limits", type_="check")
    op.drop_column("transaction_limits", "usage_month_key")
    op.drop_column("transaction_limits", "usage_day_key")
    op.drop_column("transaction_limits", "monthly_spent_minor")
    op.drop_column("transaction_limits", "daily_spent_minor")

    op.drop_constraint("chk_user_cred_otp_failed_non_neg", "user_credentials", type_="check")
    op.drop_column("user_credentials", "otp_failed_attempts")
    op.drop_column("user_credentials", "last_totp_step")
    op.drop_column("user_credentials", "mfa_recovery_hashes")

    op.drop_constraint("chk_wallets_frozen_by", "wallets", type_="check")
    op.drop_column("wallets", "frozen_by")

    op.drop_constraint("chk_users_kyc_tier", "users", type_="check")
    op.drop_column("users", "kyc_tier")
