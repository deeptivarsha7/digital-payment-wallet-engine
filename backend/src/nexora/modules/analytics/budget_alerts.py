import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.enums import TransactionStatus, TransactionType
from nexora.core.money import format_minor
from nexora.modules.analytics.models import SpendingBudget
from nexora.modules.ledger.models import LedgerTransaction
from nexora.modules.notification.models import Notification
from nexora.modules.wallet.models import Wallet


async def evaluate_budget_thresholds(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    currency: str,
    category: str,
) -> None:
    """Emit a once-per-month threshold alert notification when category spending hits >=80% or >100% of budget."""
    budget = (
        await session.execute(
            select(SpendingBudget).where(
                SpendingBudget.user_id == user_id,
                SpendingBudget.category == category,
                SpendingBudget.currency == currency,
            )
        )
    ).scalar_one_or_none()
    if budget is None or budget.monthly_limit_minor <= 0:
        return

    w_res = await session.execute(
        select(Wallet.id).where(Wallet.user_id == user_id, Wallet.currency == currency)
    )
    wallet_ids = list(w_res.scalars().all())
    if not wallet_ids:
        return

    now = datetime.now(UTC)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    spent_res = await session.execute(
        select(func.coalesce(func.sum(LedgerTransaction.amount_minor), 0)).where(
            LedgerTransaction.source_wallet_id.in_(wallet_ids),
            LedgerTransaction.category == category,
            LedgerTransaction.tx_type.in_(
                (
                    TransactionType.TRANSFER.value,
                    TransactionType.MERCHANT_PAYMENT.value,
                    TransactionType.WITHDRAWAL.value,
                )
            ),
            LedgerTransaction.status.in_(
                (TransactionStatus.SUCCEEDED.value, TransactionStatus.PARTIALLY_REFUNDED.value)
            ),
            LedgerTransaction.created_at >= month_start,
        )
    )
    spent_minor = int(spent_res.scalar_one())
    pct = (spent_minor / budget.monthly_limit_minor) * 100.0
    if spent_minor > budget.monthly_limit_minor:
        tier = "EXCEEDED"
        severity = "ALERT"
        title = f"Budget Exceeded: {category.replace('_', ' ').title()}"
        msg = (
            f"Monthly {category.replace('_', ' ').lower()} spend reached "
            f"{format_minor(spent_minor, currency)} ({pct:.0f}% of your {format_minor(budget.monthly_limit_minor, currency)} limit)."
        )
    elif pct >= 80.0:
        tier = "WARNING_80"
        severity = "WARNING"
        title = f"Budget Approaching Limit: {category.replace('_', ' ').title()}"
        msg = (
            f"You have used {pct:.0f}% ({format_minor(spent_minor, currency)}) "
            f"of your {format_minor(budget.monthly_limit_minor, currency)} monthly {category.replace('_', ' ').lower()} budget."
        )
    else:
        return

    alert_key = f"{budget.id}:{month_start.strftime('%Y-%m')}:{tier}"
    existing_res = await session.execute(
        select(Notification).where(
            Notification.user_id == user_id,
            Notification.category == "BUDGET",
            Notification.created_at >= month_start,
        )
    )
    for note in existing_res.scalars().all():
        if note.metadata_json.get("budget_alert_key") == alert_key:
            return

    session.add(
        Notification(
            user_id=user_id,
            title=title,
            message=msg,
            category="BUDGET",
            severity=severity,
            metadata_json={"budget_alert_key": alert_key, "category": category, "currency": currency},
        )
    )
