from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.database import get_db
from nexora.core.enums import SpendingCategory, TransactionStatus, TransactionType
from nexora.core.money import format_minor, validate_currency
from nexora.modules.analytics.models import SpendingBudget
from nexora.modules.auth.dependencies import AuthContext, get_current_auth
from nexora.modules.ledger.models import LedgerTransaction
from nexora.modules.wallet.models import Wallet

router = APIRouter(prefix="/analytics", tags=["Spending Intelligence"])


class UpsertBudgetRequest(BaseModel):
    category: SpendingCategory
    currency: str = Field(default="INR", min_length=3, max_length=3)
    monthly_limit_minor: int = Field(gt=0)


@router.get("/spending")
async def get_spending_summary(
    currency: str = Query(default="INR", min_length=3, max_length=3),
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    spec = validate_currency(currency)
    w_res = await db.execute(
        select(Wallet.id).where(Wallet.user_id == auth.user.id, Wallet.currency == spec.code)
    )
    wallet_ids = list(w_res.scalars().all())
    if not wallet_ids:
        return {"currency": spec.code, "total_spent_minor": 0, "categories": [], "budgets": []}

    month_start = datetime.now(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    outgoing_types = (
        TransactionType.TRANSFER.value,
        TransactionType.MERCHANT_PAYMENT.value,
        TransactionType.WITHDRAWAL.value,
    )
    res = await db.execute(
        select(
            LedgerTransaction.category,
            func.coalesce(func.sum(LedgerTransaction.amount_minor), 0),
            func.count(LedgerTransaction.id),
        )
        .where(
            LedgerTransaction.source_wallet_id.in_(wallet_ids),
            LedgerTransaction.tx_type.in_(outgoing_types),
            LedgerTransaction.status.in_(
                (TransactionStatus.SUCCEEDED.value, TransactionStatus.PARTIALLY_REFUNDED.value)
            ),
            LedgerTransaction.created_at >= month_start,
        )
        .group_by(LedgerTransaction.category)
    )
    by_cat: dict[str, dict[str, Any]] = {}
    total_spent = 0
    for cat, total, cnt in res.all():
        amt = int(total)
        total_spent += amt
        by_cat[cat] = {
            "category": cat,
            "spent_minor": amt,
            "spent_formatted": format_minor(amt, spec.code),
            "tx_count": int(cnt),
        }

    b_res = await db.execute(
        select(SpendingBudget).where(
            SpendingBudget.user_id == auth.user.id,
            SpendingBudget.currency == spec.code,
        )
    )
    budgets = []
    for b in b_res.scalars().all():
        spent = int(by_cat.get(b.category, {}).get("spent_minor", 0))
        pct = round((spent / b.monthly_limit_minor) * 100, 1) if b.monthly_limit_minor else 0.0
        budgets.append(
            {
                "id": str(b.id),
                "category": b.category,
                "currency": b.currency,
                "monthly_limit_minor": b.monthly_limit_minor,
                "monthly_limit_formatted": format_minor(b.monthly_limit_minor, b.currency),
                "spent_minor": spent,
                "spent_formatted": format_minor(spent, b.currency),
                "utilization_percent": pct,
                "over_budget": spent > b.monthly_limit_minor,
            }
        )

    return {
        "currency": spec.code,
        "total_spent_minor": total_spent,
        "total_spent_formatted": format_minor(total_spent, spec.code),
        "categories": list(by_cat.values()),
        "budgets": budgets,
    }


@router.put("/budgets")
async def upsert_budget(
    body: UpsertBudgetRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    spec = validate_currency(body.currency)
    res = await db.execute(
        select(SpendingBudget).where(
            SpendingBudget.user_id == auth.user.id,
            SpendingBudget.category == body.category.value,
            SpendingBudget.currency == spec.code,
        )
    )
    budget = res.scalar_one_or_none()
    if budget is None:
        budget = SpendingBudget(
            user_id=auth.user.id,
            category=body.category.value,
            currency=spec.code,
            monthly_limit_minor=body.monthly_limit_minor,
        )
        db.add(budget)
    else:
        budget.monthly_limit_minor = body.monthly_limit_minor
    await db.commit()
    return {
        "id": str(budget.id),
        "category": budget.category,
        "currency": budget.currency,
        "monthly_limit_minor": budget.monthly_limit_minor,
    }
