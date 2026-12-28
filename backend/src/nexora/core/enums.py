from enum import StrEnum


class UserRole(StrEnum):
    CUSTOMER = "CUSTOMER"
    MERCHANT = "MERCHANT"
    SUPPORT_AGENT = "SUPPORT_AGENT"
    RISK_OFFICER = "RISK_OFFICER"
    FINANCE_OPERATOR = "FINANCE_OPERATOR"
    APPROVER = "APPROVER"
    ADMIN = "ADMIN"
    SUPER_ADMIN = "SUPER_ADMIN"


ADMIN_ROLES: frozenset[UserRole] = frozenset(
    {
        UserRole.SUPPORT_AGENT,
        UserRole.RISK_OFFICER,
        UserRole.FINANCE_OPERATOR,
        UserRole.APPROVER,
        UserRole.ADMIN,
        UserRole.SUPER_ADMIN,
    }
)

PRIVILEGED_FINANCE_ROLES: frozenset[UserRole] = frozenset(
    {
        UserRole.FINANCE_OPERATOR,
        UserRole.ADMIN,
        UserRole.SUPER_ADMIN,
    }
)


class UserStatus(StrEnum):
    PENDING_VERIFICATION = "PENDING_VERIFICATION"
    ACTIVE = "ACTIVE"
    LOCKED = "LOCKED"
    SUSPENDED = "SUSPENDED"


class WalletStatus(StrEnum):
    ACTIVE = "ACTIVE"
    FROZEN = "FROZEN"
    REVIEW = "REVIEW"
    SUSPENDED = "SUSPENDED"
    CLOSED = "CLOSED"


class PaymentIntentStatus(StrEnum):
    CREATED = "CREATED"
    AUTHORIZED = "AUTHORIZED"
    CAPTURED = "CAPTURED"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"


class SupportCaseStatus(StrEnum):
    OPEN = "OPEN"
    IN_PROGRESS = "IN_PROGRESS"
    WAITING_CUSTOMER = "WAITING_CUSTOMER"
    RESOLVED = "RESOLVED"
    CLOSED = "CLOSED"


class SupportCasePriority(StrEnum):
    LOW = "LOW"
    NORMAL = "NORMAL"
    HIGH = "HIGH"
    URGENT = "URGENT"


class AccountingCategory(StrEnum):
    ASSET = "ASSET"
    LIABILITY = "LIABILITY"
    REVENUE = "REVENUE"
    EQUITY = "EQUITY"


class NormalBalance(StrEnum):
    DEBIT = "DEBIT"
    CREDIT = "CREDIT"


class LedgerAccountType(StrEnum):
    WALLET_AVAILABLE = "WALLET_AVAILABLE"
    WALLET_HELD = "WALLET_HELD"
    SYSTEM_EXTERNAL_FUNDING = "SYSTEM_EXTERNAL_FUNDING"
    SYSTEM_EXTERNAL_WITHDRAWAL = "SYSTEM_EXTERNAL_WITHDRAWAL"
    SYSTEM_FEE_REVENUE = "SYSTEM_FEE_REVENUE"
    SYSTEM_SETTLEMENT_CLEARING = "SYSTEM_SETTLEMENT_CLEARING"
    SYSTEM_FX_LIQUIDITY = "SYSTEM_FX_LIQUIDITY"
    SYSTEM_ADJUSTMENT = "SYSTEM_ADJUSTMENT"


ACCOUNT_TYPE_DEFAULTS: dict[LedgerAccountType, tuple[AccountingCategory, NormalBalance]] = {
    LedgerAccountType.WALLET_AVAILABLE: (AccountingCategory.LIABILITY, NormalBalance.CREDIT),
    LedgerAccountType.WALLET_HELD: (AccountingCategory.LIABILITY, NormalBalance.CREDIT),
    LedgerAccountType.SYSTEM_FEE_REVENUE: (AccountingCategory.REVENUE, NormalBalance.CREDIT),
    LedgerAccountType.SYSTEM_EXTERNAL_FUNDING: (AccountingCategory.ASSET, NormalBalance.DEBIT),
    LedgerAccountType.SYSTEM_EXTERNAL_WITHDRAWAL: (AccountingCategory.ASSET, NormalBalance.DEBIT),
    LedgerAccountType.SYSTEM_SETTLEMENT_CLEARING: (AccountingCategory.ASSET, NormalBalance.DEBIT),
    LedgerAccountType.SYSTEM_FX_LIQUIDITY: (AccountingCategory.ASSET, NormalBalance.DEBIT),
    LedgerAccountType.SYSTEM_ADJUSTMENT: (AccountingCategory.EQUITY, NormalBalance.CREDIT),
}


class EntryType(StrEnum):
    DEBIT = "DEBIT"
    CREDIT = "CREDIT"


class TransactionType(StrEnum):
    FUNDING = "FUNDING"
    TRANSFER = "TRANSFER"
    WITHDRAWAL = "WITHDRAWAL"
    MERCHANT_PAYMENT = "MERCHANT_PAYMENT"
    MERCHANT_SETTLEMENT = "MERCHANT_SETTLEMENT"
    REFUND = "REFUND"
    REVERSAL = "REVERSAL"
    HOLD = "HOLD"
    HOLD_RELEASE = "HOLD_RELEASE"
    HOLD_CAPTURE = "HOLD_CAPTURE"
    FX_SELL = "FX_SELL"
    FX_BUY = "FX_BUY"
    ADJUSTMENT = "ADJUSTMENT"


class PostingPhase(StrEnum):
    CREDIT = "CREDIT"
    TRANSFER = "TRANSFER"
    HOLD = "HOLD"
    CAPTURE = "CAPTURE"
    RELEASE = "RELEASE"
    PAYMENT = "PAYMENT"
    SETTLEMENT = "SETTLEMENT"
    REFUND = "REFUND"
    REVERSAL = "REVERSAL"
    FX_SELL = "FX_SELL"
    FX_BUY = "FX_BUY"
    FEE = "FEE"
    ADJUSTMENT = "ADJUSTMENT"


class TransactionStatus(StrEnum):
    CREATED = "CREATED"
    PENDING = "PENDING"
    REQUIRES_ACTION = "REQUIRES_ACTION"
    PROCESSING = "PROCESSING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"
    UNKNOWN = "UNKNOWN"
    REVERSED = "REVERSED"
    PARTIALLY_REFUNDED = "PARTIALLY_REFUNDED"
    REFUNDED = "REFUNDED"
    DISPUTED = "DISPUTED"


# Explicit state-transition table enforced on every transaction status mutation
ALLOWED_TX_TRANSITIONS: dict[TransactionStatus, frozenset[TransactionStatus]] = {
    TransactionStatus.CREATED: frozenset(
        {
            TransactionStatus.PENDING,
            TransactionStatus.PROCESSING,
            TransactionStatus.SUCCEEDED,
            TransactionStatus.FAILED,
            TransactionStatus.CANCELLED,
        }
    ),
    TransactionStatus.PENDING: frozenset(
        {
            TransactionStatus.REQUIRES_ACTION,
            TransactionStatus.PROCESSING,
            TransactionStatus.SUCCEEDED,
            TransactionStatus.FAILED,
            TransactionStatus.CANCELLED,
            TransactionStatus.EXPIRED,
            TransactionStatus.UNKNOWN,
        }
    ),
    TransactionStatus.REQUIRES_ACTION: frozenset(
        {
            TransactionStatus.PROCESSING,
            TransactionStatus.SUCCEEDED,
            TransactionStatus.FAILED,
            TransactionStatus.CANCELLED,
            TransactionStatus.EXPIRED,
        }
    ),
    TransactionStatus.PROCESSING: frozenset(
        {
            TransactionStatus.SUCCEEDED,
            TransactionStatus.FAILED,
            TransactionStatus.UNKNOWN,
        }
    ),
    TransactionStatus.UNKNOWN: frozenset(
        {
            TransactionStatus.SUCCEEDED,
            TransactionStatus.FAILED,
            TransactionStatus.REVERSED,
        }
    ),
    TransactionStatus.SUCCEEDED: frozenset(
        {
            TransactionStatus.PARTIALLY_REFUNDED,
            TransactionStatus.REFUNDED,
            TransactionStatus.REVERSED,
            TransactionStatus.DISPUTED,
        }
    ),
    TransactionStatus.PARTIALLY_REFUNDED: frozenset(
        {
            TransactionStatus.PARTIALLY_REFUNDED,
            TransactionStatus.REFUNDED,
            TransactionStatus.DISPUTED,
        }
    ),
    TransactionStatus.DISPUTED: frozenset(
        {
            TransactionStatus.SUCCEEDED,
            TransactionStatus.PARTIALLY_REFUNDED,
            TransactionStatus.REFUNDED,
            TransactionStatus.REVERSED,
        }
    ),
    TransactionStatus.FAILED: frozenset(),
    TransactionStatus.CANCELLED: frozenset(),
    TransactionStatus.EXPIRED: frozenset(),
    TransactionStatus.REVERSED: frozenset(),
    TransactionStatus.REFUNDED: frozenset(),
}


class HoldStatus(StrEnum):
    ACTIVE = "ACTIVE"
    CAPTURED = "CAPTURED"
    RELEASED = "RELEASED"
    EXPIRED = "EXPIRED"


class IdempotencyStatus(StrEnum):
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class PaymentMethodType(StrEnum):
    BANK_ACCOUNT = "BANK_ACCOUNT"
    DEBIT_CARD = "DEBIT_CARD"
    UPI_GATEWAY = "UPI_GATEWAY"


class PaymentRequestStatus(StrEnum):
    PENDING = "PENDING"
    ACCEPTED = "ACCEPTED"
    DECLINED = "DECLINED"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"


class RefundStatus(StrEnum):
    PENDING = "PENDING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"


class DisputeStatus(StrEnum):
    OPEN = "OPEN"
    UNDER_REVIEW = "UNDER_REVIEW"
    RESOLVED_REFUNDED = "RESOLVED_REFUNDED"
    RESOLVED_REJECTED = "RESOLVED_REJECTED"
    CLOSED = "CLOSED"


class RecurringFrequency(StrEnum):
    DAILY = "DAILY"
    WEEKLY = "WEEKLY"
    MONTHLY = "MONTHLY"


class RecurringStatus(StrEnum):
    ACTIVE = "ACTIVE"
    PAUSED = "PAUSED"
    CANCELLED = "CANCELLED"
    COMPLETED = "COMPLETED"


class RiskDecision(StrEnum):
    ALLOW = "ALLOW"
    REQUIRE_STEP_UP_AUTH = "REQUIRE_STEP_UP_AUTH"
    REVIEW = "REVIEW"
    REJECT = "REJECT"


class OutboxStatus(StrEnum):
    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    RETRYING = "RETRYING"
    PUBLISHED = "PUBLISHED"
    POISON = "POISON"


class DiscrepancyType(StrEnum):
    MATCHED = "MATCHED"
    STATUS_MISMATCH = "STATUS_MISMATCH"
    AMOUNT_MISMATCH = "AMOUNT_MISMATCH"
    MISSING_INTERNAL = "MISSING_INTERNAL"
    MISSING_PROVIDER = "MISSING_PROVIDER"


class DiscrepancyResolutionStatus(StrEnum):
    OPEN = "OPEN"
    RESOLVED_RECOVERED = "RESOLVED_RECOVERED"
    RESOLVED_IGNORED = "RESOLVED_IGNORED"
    ESCALATED = "ESCALATED"


class ProviderSimMode(StrEnum):
    SUCCESS = "SUCCESS"
    FAIL = "FAIL"
    DELAYED = "DELAYED"
    TIMEOUT = "TIMEOUT"
    UNAVAILABLE = "UNAVAILABLE"
    UNKNOWN = "UNKNOWN"
    DUPLICATE_WEBHOOK = "DUPLICATE_WEBHOOK"
    OUT_OF_ORDER = "OUT_OF_ORDER"


class SpendingCategory(StrEnum):
    TRANSFERS = "TRANSFERS"
    MERCHANT_RETAIL = "MERCHANT_RETAIL"
    FOOD_DINING = "FOOD_DINING"
    UTILITIES = "UTILITIES"
    TRAVEL = "TRAVEL"
    FUNDING = "FUNDING"
    WITHDRAWAL = "WITHDRAWAL"
    FX_EXCHANGE = "FX_EXCHANGE"
    REFUND = "REFUND"
    OTHER = "OTHER"


class KycTier(StrEnum):
    BASIC = "BASIC"
    VERIFIED = "VERIFIED"
    FULL = "FULL"


class WalletFrozenBy(StrEnum):
    OWNER = "OWNER"
    ADMIN = "ADMIN"
    SYSTEM = "SYSTEM"


class AdminApprovalStatus(StrEnum):
    PENDING = "PENDING"
    EXECUTED = "EXECUTED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"
