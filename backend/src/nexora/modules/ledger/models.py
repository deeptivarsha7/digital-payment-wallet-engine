import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from nexora.core.database import Base
from nexora.modules.user.models import utcnow


class LedgerTransaction(Base):
    __tablename__ = "ledger_transactions"
    __table_args__ = (
        CheckConstraint(
            "amount_minor > 0 AND amount_minor <= 100000000000000",
            name="chk_tx_amount_bounds",
        ),
        CheckConstraint("fee_minor >= 0", name="chk_tx_fee_non_negative"),
        CheckConstraint(
            "refunded_amount_minor >= 0 AND refunded_amount_minor <= amount_minor",
            name="chk_tx_refunded_bounds",
        ),
        CheckConstraint(
            "currency IN ('INR','USD','EUR','GBP','SGD','AED','JPY','BHD')",
            name="chk_tx_currency_supported",
        ),
        CheckConstraint(
            "status IN ('CREATED','PENDING','REQUIRES_ACTION','PROCESSING','SUCCEEDED','FAILED',"
            "'CANCELLED','EXPIRED','UNKNOWN','REVERSED','PARTIALLY_REFUNDED','REFUNDED','DISPUTED')",
            name="chk_tx_status",
        ),
        Index("idx_transaction_status", "status"),
        Index("idx_tx_initiator_time", "initiator_user_id", "created_at"),
        Index("idx_tx_source_time", "source_wallet_id", "created_at"),
        Index("idx_tx_dest_time", "destination_wallet_id", "created_at"),
        Index(
            "idx_tx_active_pending",
            "status",
            "created_at",
            postgresql_where=text("status IN ('PENDING','PROCESSING','UNKNOWN','REQUIRES_ACTION')"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    reference: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    tx_type: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    fee_minor: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    refunded_amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    initiator_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    source_wallet_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("wallets.id", ondelete="RESTRICT"), nullable=True
    )
    destination_wallet_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("wallets.id", ondelete="RESTRICT"), nullable=True
    )
    related_transaction_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ledger_transactions.id", ondelete="RESTRICT"), nullable=True
    )
    external_reference: Mapped[str | None] = mapped_column(String(128), unique=True, nullable=True)
    category: Mapped[str] = mapped_column(String(32), nullable=False, default="OTHER")
    description: Mapped[str | None] = mapped_column(String(500), nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class LedgerPostingBatch(Base):
    """Immutable double-entry posting group binding ledger_entries strictly to a transaction phase."""

    __tablename__ = "ledger_posting_batches"
    __table_args__ = (
        CheckConstraint(
            "posting_phase IN ('CREDIT','TRANSFER','HOLD','CAPTURE','RELEASE','PAYMENT',"
            "'SETTLEMENT','REFUND','REVERSAL','FX_SELL','FX_BUY','FEE','ADJUSTMENT')",
            name="chk_posting_batch_phase",
        ),
        CheckConstraint(
            "principal_minor > 0 AND principal_minor <= 100000000000000",
            name="chk_posting_batch_principal_bounds",
        ),
        CheckConstraint(
            "fee_minor >= 0 AND fee_minor <= 100000000000000",
            name="chk_posting_batch_fee_bounds",
        ),
        CheckConstraint(
            "currency IN ('INR','USD','EUR','GBP','SGD','AED','JPY','BHD')",
            name="chk_posting_batch_currency",
        ),
        CheckConstraint("status IN ('POSTED')", name="chk_posting_batch_status"),
        UniqueConstraint("transaction_id", "posting_phase", name="uq_posting_batch_tx_phase"),
        Index(
            "uq_posting_batch_withdrawal_terminal",
            "transaction_id",
            unique=True,
            postgresql_where=text("posting_phase IN ('CAPTURE','RELEASE')"),
        ),
        Index(
            "uq_posting_batch_single_phase",
            "transaction_id",
            unique=True,
            postgresql_where=text("posting_phase NOT IN ('HOLD','CAPTURE','RELEASE')"),
        ),
        Index("idx_posting_batches_tx", "transaction_id", "batch_sequence"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    transaction_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ledger_transactions.id", ondelete="RESTRICT"), nullable=False
    )
    posting_phase: Mapped[str] = mapped_column(String(32), nullable=False)
    batch_sequence: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    principal_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    fee_minor: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    operation_reference: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="POSTED")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class LedgerEntry(Base):
    """Immutable double-entry accounting leg. Protected against UPDATE/DELETE by PostgreSQL triggers."""

    __tablename__ = "ledger_entries"
    __table_args__ = (
        CheckConstraint("entry_type IN ('DEBIT','CREDIT')", name="chk_ledger_entry_type"),
        CheckConstraint(
            "amount_minor > 0 AND amount_minor <= 100000000000000",
            name="chk_ledger_entry_amount_bounds",
        ),
        CheckConstraint(
            "currency IN ('INR','USD','EUR','GBP','SGD','AED','JPY','BHD')",
            name="chk_ledger_entry_currency_supported",
        ),
        Index("idx_ledger_account_time", "account_id", "created_at"),
        Index("idx_ledger_tx", "transaction_id"),
        Index("idx_ledger_batch", "posting_batch_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    transaction_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ledger_transactions.id", ondelete="RESTRICT"), nullable=False
    )
    posting_batch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ledger_posting_batches.id", ondelete="RESTRICT"), nullable=False
    )
    account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ledger_accounts.id", ondelete="RESTRICT"), nullable=False
    )
    entry_type: Mapped[str] = mapped_column(String(10), nullable=False)
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    balance_after_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    description: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
