import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from nexora.core.database import Base
from nexora.core.enums import AdminApprovalStatus
from nexora.modules.user.models import utcnow


class AdminApprovalRequest(Base):
    """Dual-control maker-checker approval record for sensitive admin operations."""

    __tablename__ = "admin_approval_requests"
    __table_args__ = (
        CheckConstraint(
            "action IN ('TRANSACTION_REVERSE','HIGH_VALUE_REFUND','WALLET_LIMITS_UPDATE','ROLE_CHANGE','MANUAL_ADJUSTMENT','WALLET_UNFREEZE','FEE_POLICY_UPDATE','CONFIG_ROLLBACK','PROVIDER_SECRET_ROTATE')",
            name="chk_admin_approval_action",
        ),
        CheckConstraint(
            "status IN ('PENDING','EXECUTED','REJECTED','EXPIRED')",
            name="chk_admin_approval_status",
        ),
        CheckConstraint(
            "approved_by_user_id IS NULL OR requested_by_user_id <> approved_by_user_id",
            name="chk_admin_approval_distinct_checker",
        ),
        Index("idx_admin_approvals_status_created", "status", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    action: Mapped[str] = mapped_column(String(48), nullable=False)
    target_type: Mapped[str] = mapped_column(String(32), nullable=False)
    target_id: Mapped[str] = mapped_column(String(128), nullable=False)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    reason: Mapped[str] = mapped_column(String(255), nullable=False)
    requested_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    approved_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(24), nullable=False, default=AdminApprovalStatus.PENDING.value)
    decision_note: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
