import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.database import get_db
from nexora.core.enums import SpendingCategory, TransactionStatus, TransactionType
from nexora.core.exceptions import NotFoundError
from nexora.core.money import StrictMoneyMinor, format_minor, validate_currency
from nexora.modules.account.models import LedgerAccount, WalletBalance
from nexora.modules.analytics.models import SpendingBudget
from nexora.modules.auth.dependencies import AuthContext, get_current_auth
from nexora.modules.fx.rates import convert_minor_at_mid, get_mid_market_rate
from nexora.modules.ledger.models import LedgerTransaction
from nexora.modules.wallet.models import Wallet

router = APIRouter(prefix="/analytics", tags=["Spending Intelligence"])


class UpsertBudgetRequest(BaseModel):
    category: SpendingCategory
    currency: str = Field(default="INR", min_length=3, max_length=3)
    monthly_limit_minor: StrictMoneyMinor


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


@router.delete("/budgets/{budget_id}")
async def delete_budget(
    budget_id: uuid.UUID,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    budget = await db.get(SpendingBudget, budget_id)
    if budget is None or budget.user_id != auth.user.id:
        raise NotFoundError("BUDGET_NOT_FOUND", "Spending budget not found.")
    await db.delete(budget)
    await db.commit()
    return {"status": "deleted", "id": str(budget_id)}


@router.get("/cashflow")
async def get_cashflow_series(
    currency: str = Query(default="INR", min_length=3, max_length=3),
    days: int = Query(default=14, ge=7, le=90),
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    """Return daily inflow vs outflow time-series across user wallets in the requested currency."""
    spec = validate_currency(currency)
    w_res = await db.execute(
        select(Wallet.id).where(Wallet.user_id == auth.user.id, Wallet.currency == spec.code)
    )
    wallet_ids = set(w_res.scalars().all())
    now = datetime.now(UTC)
    start_date = (now - timedelta(days=days - 1)).date()
    start_dt = datetime.combine(start_date, datetime.min.time(), tzinfo=UTC)

    buckets: dict[str, dict[str, int]] = {}
    for idx in range(days):
        day_key = (start_date + timedelta(days=idx)).isoformat()
        buckets[day_key] = {"inflow": 0, "outflow": 0}

    if wallet_ids:
        settled_statuses = (
            TransactionStatus.SUCCEEDED.value,
            TransactionStatus.PARTIALLY_REFUNDED.value,
            TransactionStatus.REFUNDED.value,
        )
        tx_res = await db.execute(
            select(LedgerTransaction).where(
                LedgerTransaction.currency == spec.code,
                LedgerTransaction.status.in_(settled_statuses),
                LedgerTransaction.created_at >= start_dt,
                (
                    LedgerTransaction.source_wallet_id.in_(wallet_ids)
                    | LedgerTransaction.destination_wallet_id.in_(wallet_ids)
                ),
            )
        )
        for tx in tx_res.scalars().all():
            day_key = tx.created_at.astimezone(UTC).date().isoformat()
            if day_key not in buckets:
                continue
            is_src = tx.source_wallet_id in wallet_ids
            is_dst = tx.destination_wallet_id in wallet_ids
            if is_src and not is_dst:
                buckets[day_key]["outflow"] += tx.amount_minor + tx.fee_minor
            elif is_dst and not is_src:
                buckets[day_key]["inflow"] += tx.amount_minor

    total_in = sum(b["inflow"] for b in buckets.values())
    total_out = sum(b["outflow"] for b in buckets.values())
    return {
        "currency": spec.code,
        "days": days,
        "total_inflow_minor": total_in,
        "total_inflow_formatted": format_minor(total_in, spec.code),
        "total_outflow_minor": total_out,
        "total_outflow_formatted": format_minor(total_out, spec.code),
        "net_flow_minor": total_in - total_out,
        "series": [
            {
                "date": day_key,
                "label": day_key[5:],
                "inflow_minor": vals["inflow"],
                "outflow_minor": vals["outflow"],
                "inflow_formatted": format_minor(vals["inflow"], spec.code),
                "outflow_formatted": format_minor(vals["outflow"], spec.code),
            }
            for day_key, vals in buckets.items()
        ],
    }


@router.get("/portfolio")
async def get_consolidated_portfolio(
    base_currency: str = Query(default="INR", min_length=3, max_length=3),
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    """Aggregate all multi-currency wallet balances into one consolidated base valuation."""
    base_spec = validate_currency(base_currency)
    w_res = await db.execute(select(Wallet).where(Wallet.user_id == auth.user.id))
    wallets = list(w_res.scalars().all())
    if not wallets:
        return {
            "base_currency": base_spec.code,
            "total_available_minor": 0,
            "total_available_formatted": format_minor(0, base_spec.code),
            "total_portfolio_minor": 0,
            "total_portfolio_formatted": format_minor(0, base_spec.code),
            "breakdown": [],
        }

    wallet_ids = [w.id for w in wallets]
    bal_res = await db.execute(
        select(LedgerAccount.wallet_id, LedgerAccount.account_type, WalletBalance.balance_minor)
        .join(WalletBalance, WalletBalance.account_id == LedgerAccount.id)
        .where(LedgerAccount.wallet_id.in_(wallet_ids))
    )
    bal_map: dict[uuid.UUID, dict[str, int]] = {}
    for wid, acct_type, bal_minor in bal_res.all():
        if wid is None:
            continue
        bal_map.setdefault(wid, {"WALLET_AVAILABLE": 0, "WALLET_HELD": 0})[acct_type] = int(bal_minor)

    total_avail_base = 0
    total_all_base = 0
    entries: list[dict[str, Any]] = []
    for w in wallets:
        wb = bal_map.get(w.id, {"WALLET_AVAILABLE": 0, "WALLET_HELD": 0})
        avail = wb["WALLET_AVAILABLE"]
        held = wb["WALLET_HELD"]
        tot = avail + held
        converted_avail = convert_minor_at_mid(avail, w.currency, base_spec.code)
        converted_tot = convert_minor_at_mid(tot, w.currency, base_spec.code)
        total_avail_base += converted_avail
        total_all_base += converted_tot
        entries.append(
            {
                "wallet_id": str(w.id),
                "wallet_reference": w.wallet_reference,
                "label": w.label,
                "currency": w.currency,
                "status": w.status,
                "native_total_minor": tot,
                "native_total_formatted": format_minor(tot, w.currency),
                "converted_total_minor": converted_tot,
                "converted_total_formatted": format_minor(converted_tot, base_spec.code),
                "rate_to_base": str(get_mid_market_rate(w.currency, base_spec.code)),
            }
        )

    for entry in entries:
        entry["share_percent"] = (
            round((int(entry["converted_total_minor"]) / total_all_base) * 100, 1)
            if total_all_base > 0
            else 0.0
        )

    return {
        "base_currency": base_spec.code,
        "total_available_minor": total_avail_base,
        "total_available_formatted": format_minor(total_avail_base, base_spec.code),
        "total_portfolio_minor": total_all_base,
        "total_portfolio_formatted": format_minor(total_all_base, base_spec.code),
        "breakdown": sorted(entries, key=lambda x: int(x["converted_total_minor"]), reverse=True),
    }
