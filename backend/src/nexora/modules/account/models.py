import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from nexora.core.database import Base
from nexora.modules.user.models import utcnow


class LedgerAccount(Base):
    __tablename__ = "ledger_accounts"
    __table_args__ = (
        CheckConstraint(
            "account_type IN ('WALLET_AVAILABLE','WALLET_HELD','SYSTEM_EXTERNAL_FUNDING',"
            "'SYSTEM_EXTERNAL_WITHDRAWAL','SYSTEM_FEE_REVENUE','SYSTEM_SETTLEMENT_CLEARING','SYSTEM_FX_LIQUIDITY','SYSTEM_ADJUSTMENT')",
            name="chk_ledger_account_type",
        ),
        CheckConstraint(
            "accounting_category IN ('ASSET','LIABILITY','REVENUE','EQUITY')",
            name="chk_ledger_accounting_category",
        ),
        CheckConstraint(
            "normal_balance IN ('DEBIT','CREDIT')",
            name="chk_ledger_normal_balance",
        ),
        CheckConstraint(
            "currency IN ('INR','USD','EUR','GBP','SGD','AED','JPY','BHD')",
            name="chk_ledger_acct_currency_supported",
        ),
        CheckConstraint(
            "(account_type IN ('WALLET_AVAILABLE','WALLET_HELD') AND accounting_category = 'LIABILITY' AND normal_balance = 'CREDIT') "
            "OR (account_type IN ('SYSTEM_EXTERNAL_FUNDING','SYSTEM_EXTERNAL_WITHDRAWAL','SYSTEM_SETTLEMENT_CLEARING','SYSTEM_FX_LIQUIDITY') AND accounting_category = 'ASSET' AND normal_balance = 'DEBIT') "
            "OR (account_type = 'SYSTEM_FEE_REVENUE' AND accounting_category = 'REVENUE' AND normal_balance = 'CREDIT') "
            "OR (account_type = 'SYSTEM_ADJUSTMENT' AND accounting_category = 'EQUITY' AND normal_balance = 'CREDIT')",
            name="chk_ledger_acct_category_normal_map",
        ),
        UniqueConstraint("id", "currency", name="uq_ledger_account_id_currency"),
        UniqueConstraint("wallet_id", "account_type", name="uq_ledger_account_wallet_type"),
        Index("idx_ledger_accounts_system", "is_system", "account_type", "currency"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    account_code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    wallet_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("wallets.id", ondelete="RESTRICT"), nullable=True
    )
    account_type: Mapped[str] = mapped_column(String(40), nullable=False)
    accounting_category: Mapped[str] = mapped_column(String(20), nullable=False, default="LIABILITY")
    normal_balance: Mapped[str] = mapped_column(String(10), nullable=False, default="CREDIT")
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    is_system: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    allow_negative: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class WalletBalance(Base):
    """Materialized projection of ledger account balances, updated atomically with ledger entries."""

    __tablename__ = "wallet_balances"
    __table_args__ = (
        CheckConstraint(
            "wallet_id IS NULL OR balance_minor >= 0",
            name="chk_wallet_balance_non_negative",
        ),
        CheckConstraint(
            "currency IN ('INR','USD','EUR','GBP','SGD','AED','JPY','BHD')",
            name="chk_wallet_bal_currency_supported",
        ),
        ForeignKeyConstraint(
            ["account_id", "currency"],
            ["ledger_accounts.id", "ledger_accounts.currency"],
            name="fk_wb_account_currency",
            ondelete="RESTRICT",
        ),
        Index("idx_wallet_balances_wallet", "wallet_id"),
    )

    account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ledger_accounts.id", ondelete="RESTRICT"), primary_key=True
    )
    wallet_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("wallets.id", ondelete="RESTRICT"), nullable=True
    )
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    balance_minor: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )
