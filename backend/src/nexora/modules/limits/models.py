import uuid
from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from nexora.core.database import Base
from nexora.modules.user.models import utcnow


class TransactionLimit(Base):
    __tablename__ = "transaction_limits"
    __table_args__ = (
        CheckConstraint("per_transaction_limit_minor > 0", name="chk_limit_per_tx_pos"),
        CheckConstraint("daily_limit_minor >= per_transaction_limit_minor", name="chk_limit_daily_ge_tx"),
        CheckConstraint("monthly_limit_minor >= daily_limit_minor", name="chk_limit_monthly_ge_daily"),
    )

    wallet_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("wallets.id", ondelete="CASCADE"), primary_key=True
    )
    per_transaction_limit_minor: Mapped[int] = mapped_column(BigInteger, nullable=False, default=10_000_000)  # ₹1,00,000
    daily_limit_minor: Mapped[int] = mapped_column(BigInteger, nullable=False, default=25_000_000)  # ₹2,50,000
    monthly_limit_minor: Mapped[int] = mapped_column(BigInteger, nullable=False, default=100_000_000)  # ₹10,00,000
    require_step_up_above_minor: Mapped[int] = mapped_column(BigInteger, nullable=False, default=5_000_000)  # ₹50,000
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )
