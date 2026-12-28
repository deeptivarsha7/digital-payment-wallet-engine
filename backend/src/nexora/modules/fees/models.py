import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from nexora.core.database import Base
from nexora.modules.user.models import utcnow


class FeePolicy(Base):
    """Versioned transaction fee policy governing platform fee revenue legs."""

    __tablename__ = "fee_policies"
    __table_args__ = (
        CheckConstraint("policy_version >= 1", name="chk_fee_policy_version_pos"),
        CheckConstraint(
            "operation_type IN ('MERCHANT_PAYMENT','WITHDRAWAL','FX_SELL','TRANSFER')",
            name="chk_fee_policy_operation",
        ),
        CheckConstraint(
            "currency IN ('INR','USD','EUR','GBP','SGD','AED','JPY','BHD')",
            name="chk_fee_policy_currency",
        ),
        CheckConstraint("flat_fee_minor >= 0", name="chk_fee_policy_flat_non_neg"),
        CheckConstraint("fee_bps >= 0 AND fee_bps <= 2500", name="chk_fee_policy_bps_bounds"),
        CheckConstraint("min_fee_minor >= 0", name="chk_fee_policy_min_non_neg"),
        CheckConstraint(
            "max_fee_minor IS NULL OR max_fee_minor >= min_fee_minor",
            name="chk_fee_policy_max_ge_min",
        ),
        Index(
            "uq_active_fee_policy_op_curr",
            "operation_type",
            "currency",
            unique=True,
            postgresql_where=text("is_active = true"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    policy_version: Mapped[int] = mapped_column(Integer, nullable=False)
    operation_type: Mapped[str] = mapped_column(String(32), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    flat_fee_minor: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    fee_bps: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    min_fee_minor: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    max_fee_minor: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    description: Mapped[str] = mapped_column(String(255), nullable=False, default="Standard fee policy")
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
