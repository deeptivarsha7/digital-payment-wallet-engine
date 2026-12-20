import uuid
from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Index, Integer, String
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from nexora.core.database import Base
from nexora.modules.user.models import utcnow


class FxQuote(Base):
    __tablename__ = "fx_quotes"
    __table_args__ = (
        CheckConstraint("source_currency <> target_currency", name="chk_fx_quote_distinct_currencies"),
        CheckConstraint("gross_source_minor > 0 AND gross_source_minor <= 100000000000000", name="chk_fx_quote_gross_pos"),
        CheckConstraint("fee_minor >= 0", name="chk_fx_quote_fee_non_neg"),
        CheckConstraint("net_source_minor > 0", name="chk_fx_quote_net_pos"),
        CheckConstraint("target_amount_minor > 0", name="chk_fx_quote_target_pos"),
        CheckConstraint("fee_bps >= 0 AND fee_bps <= 1000", name="chk_fx_quote_fee_bps"),
        CheckConstraint("status IN ('OPEN','EXECUTED','EXPIRED')", name="chk_fx_quote_status"),
        Index("idx_fx_quotes_user_created", "user_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    quote_reference: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    source_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    target_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    gross_source_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    fee_minor: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    net_source_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    target_amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    exchange_rate_str: Mapped[str] = mapped_column(String(32), nullable=False)
    fee_bps: Mapped[int] = mapped_column(Integer, nullable=False, default=35)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="OPEN")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class FxConversion(Base):
    __tablename__ = "fx_conversions"
    __table_args__ = (
        CheckConstraint("source_currency <> target_currency", name="chk_fx_conv_distinct_currencies"),
        CheckConstraint("gross_source_minor > 0", name="chk_fx_conv_gross_pos"),
        CheckConstraint("fee_minor >= 0", name="chk_fx_conv_fee_non_neg"),
        CheckConstraint("net_source_minor > 0", name="chk_fx_conv_net_pos"),
        CheckConstraint("target_amount_minor > 0", name="chk_fx_conv_target_pos"),
        Index("idx_fx_conversions_user_created", "user_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    conversion_reference: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    quote_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("fx_quotes.id", ondelete="RESTRICT"), nullable=True, unique=True
    )
    source_wallet_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("wallets.id", ondelete="RESTRICT"), nullable=False
    )
    destination_wallet_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("wallets.id", ondelete="RESTRICT"), nullable=False
    )
    source_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    target_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    gross_source_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    fee_minor: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    net_source_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    target_amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    exchange_rate_str: Mapped[str] = mapped_column(String(32), nullable=False)
    sell_transaction_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ledger_transactions.id", ondelete="RESTRICT"), nullable=False, unique=True
    )
    buy_transaction_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ledger_transactions.id", ondelete="RESTRICT"), nullable=False, unique=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
