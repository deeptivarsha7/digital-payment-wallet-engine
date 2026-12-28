"""Central ORM model registry for SQLAlchemy metadata and Alembic migrations."""

from nexora.modules.account.models import LedgerAccount, WalletBalance
from nexora.modules.admin.models import AdminApprovalRequest
from nexora.modules.analytics.models import SpendingBudget
from nexora.modules.audit.models import AuditLog
from nexora.modules.auth.models import UserCredential, UserSession
from nexora.modules.contacts.models import Beneficiary
from nexora.modules.dispute.models import Dispute
from nexora.modules.fees.models import FeePolicy
from nexora.modules.funding.models import PaymentMethod
from nexora.modules.fx.models import FxConversion, FxQuote
from nexora.modules.idempotency.models import IdempotencyRecord
from nexora.modules.ledger.models import LedgerEntry, LedgerPostingBatch, LedgerTransaction
from nexora.modules.limits.models import TransactionLimit
from nexora.modules.merchant.models import Merchant, MerchantPaymentLink, MerchantSettlement, PaymentIntent
from nexora.modules.notification.models import Notification, NotificationPreference
from nexora.modules.outbox.models import OutboxEvent, ProcessedEvent, WorkerHeartbeat
from nexora.modules.payment_request.models import PaymentRequest
from nexora.modules.provider_sim.models import ProviderTransaction, ScheduledJob, WebhookEvent
from nexora.modules.reconciliation.models import (
    ReconciliationCheckpoint,
    ReconciliationDiscrepancy,
    ReconciliationRun,
)
from nexora.modules.recurring.models import RecurringPayment
from nexora.modules.refund.models import Refund
from nexora.modules.risk.models import RiskAssessment
from nexora.modules.support.models import SupportCase, SupportCaseNote
from nexora.modules.transaction.models import TransactionStateHistory
from nexora.modules.user.models import User
from nexora.modules.wallet.models import TransactionHold, Wallet

__all__ = [
    "AdminApprovalRequest",
    "AuditLog",
    "Beneficiary",
    "Dispute",
    "FeePolicy",
    "FxConversion",
    "FxQuote",
    "IdempotencyRecord",
    "LedgerAccount",
    "LedgerEntry",
    "LedgerPostingBatch",
    "LedgerTransaction",
    "Merchant",
    "MerchantPaymentLink",
    "MerchantSettlement",
    "Notification",
    "NotificationPreference",
    "OutboxEvent",
    "PaymentIntent",
    "PaymentMethod",
    "PaymentRequest",
    "ProcessedEvent",
    "ProviderTransaction",
    "ReconciliationCheckpoint",
    "ReconciliationDiscrepancy",
    "ReconciliationRun",
    "RecurringPayment",
    "Refund",
    "RiskAssessment",
    "ScheduledJob",
    "SpendingBudget",
    "SupportCase",
    "SupportCaseNote",
    "TransactionHold",
    "TransactionLimit",
    "TransactionStateHistory",
    "User",
    "UserCredential",
    "UserSession",
    "Wallet",
    "WalletBalance",
    "WebhookEvent",
    "WorkerHeartbeat",
]
