import uuid
from datetime import UTC, datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, Index, Integer, String, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from nexora.core.database import Base
from nexora.core.enums import KycTier, UserRole, UserStatus


def utcnow() -> datetime:
    return datetime.now(UTC)


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(
            "role IN ('CUSTOMER','MERCHANT','SUPPORT_AGENT','RISK_OFFICER','FINANCE_OPERATOR','APPROVER','ADMIN','SUPER_ADMIN')",
            name="chk_users_role",
        ),
        CheckConstraint(
            "status IN ('PENDING_VERIFICATION','ACTIVE','LOCKED','SUSPENDED')",
            name="chk_users_status",
        ),
        CheckConstraint(
            "pay_handle IS NULL OR pay_handle ~ '^[a-z0-9][a-z0-9._-]{2,35}$'",
            name="chk_users_pay_handle_format",
        ),
        CheckConstraint(
            "kyc_tier IN ('BASIC','VERIFIED','FULL')",
            name="chk_users_kyc_tier",
        ),
        Index(
            "uq_users_pay_handle_lower",
            text("lower(pay_handle)"),
            unique=True,
            postgresql_where=text("pay_handle IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    phone: Mapped[str] = mapped_column(String(32), unique=True, nullable=False, index=True)
    pay_handle: Mapped[str | None] = mapped_column(String(40), nullable=True)
    full_name: Mapped[str] = mapped_column(String(150), nullable=False)
    role: Mapped[str] = mapped_column(String(32), nullable=False, default=UserRole.CUSTOMER.value)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default=UserStatus.ACTIVE.value)
    email_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    phone_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    kyc_tier: Mapped[str] = mapped_column(String(16), nullable=False, default=KycTier.BASIC.value)
    failed_login_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )
