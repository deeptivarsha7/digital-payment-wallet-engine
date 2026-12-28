import secrets
import uuid
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.config import get_settings
from nexora.core.enums import (
    ACCOUNT_TYPE_DEFAULTS,
    ADMIN_ROLES,
    LedgerAccountType,
    TransactionStatus,
    TransactionType,
    WalletFrozenBy,
    WalletStatus,
)
from nexora.core.exceptions import AuthorizationError, ConflictError, NotFoundError, ValidationError
from nexora.core.money import format_minor, validate_currency
from nexora.modules.account.models import LedgerAccount, WalletBalance
from nexora.modules.audit.service import record_audit_log
from nexora.modules.ledger.models import LedgerTransaction
from nexora.modules.ledger.service import verify_account_ledger_integrity
from nexora.modules.limits.models import TransactionLimit
from nexora.modules.wallet.models import Wallet


def _wallet_ref(currency: str) -> str:
    return f"NXW-{currency}-{secrets.token_hex(4).upper()}"


async def create_wallet_for_user(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    currency: str = "INR",
    label: str = "Primary",
    is_default: bool = False,
) -> Wallet:
    """Create a wallet with paired AVAILABLE and HELD ledger accounts and default limits."""
    spec = validate_currency(currency)
    clean_label = label.strip() or "Primary"

    existing = await session.execute(
        select(Wallet).where(
            Wallet.user_id == user_id,
            Wallet.currency == spec.code,
            Wallet.label == clean_label,
        )
    )
    if existing.scalar_one_or_none() is not None:
        raise ConflictError(
            "WALLET_ALREADY_EXISTS",
            f"A {spec.code} wallet with label '{clean_label}' already exists.",
        )

    wallet = Wallet(
        wallet_reference=_wallet_ref(spec.code),
        user_id=user_id,
        currency=spec.code,
        label=clean_label,
        is_default=is_default,
        status=WalletStatus.ACTIVE.value,
    )
    session.add(wallet)
    await session.flush()

    for acct_type in (LedgerAccountType.WALLET_AVAILABLE, LedgerAccountType.WALLET_HELD):
        cat, norm = ACCOUNT_TYPE_DEFAULTS[acct_type]
        acct = LedgerAccount(
            account_code=f"{acct_type.value}:{wallet.id}",
            wallet_id=wallet.id,
            account_type=acct_type.value,
            accounting_category=cat.value,
            normal_balance=norm.value,
            currency=spec.code,
            is_system=False,
            allow_negative=False,
        )
        session.add(acct)
        await session.flush()
        await session.execute(
            text("SELECT fn_init_wallet_balance_projection(:account_id, :wallet_id, :currency)"),
            {"account_id": acct.id, "wallet_id": wallet.id, "currency": spec.code},
        )

    # Scale sensible default limits relative to currency precision
    scale = 10**spec.minor_unit_digits
    session.add(
        TransactionLimit(
            wallet_id=wallet.id,
            per_transaction_limit_minor=100_000 * scale,
            daily_limit_minor=250_000 * scale,
            monthly_limit_minor=1_000_000 * scale,
            require_step_up_above_minor=50_000 * scale,
        )
    )
    await session.flush()
    return wallet


async def get_owned_wallet(
    session: AsyncSession,
    *,
    wallet_id: uuid.UUID,
    user_id: uuid.UUID,
) -> Wallet:
    wallet = await session.get(Wallet, wallet_id)
    if wallet is None:
        raise NotFoundError("WALLET_NOT_FOUND", "Wallet not found.")
    if wallet.user_id != user_id:
        raise AuthorizationError("WALLET_ACCESS_DENIED", "You do not own this wallet.")
    return wallet


async def get_default_wallet_for_user(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    currency: str = "INR",
) -> Wallet:
    spec = validate_currency(currency)
    res = await session.execute(
        select(Wallet)
        .where(Wallet.user_id == user_id, Wallet.currency == spec.code)
        .order_by(Wallet.is_default.desc(), Wallet.created_at.asc())
    )
    wallet = res.scalars().first()
    if wallet is None:
        raise NotFoundError(
            "WALLET_NOT_FOUND",
            f"No {spec.code} wallet found for user.",
        )
    return wallet


async def ensure_user_wallet_for_currency(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    currency: str = "INR",
) -> Wallet:
    """Return user's existing currency wallet (preserving any FROZEN/SUSPENDED status) or create one if absent."""
    spec = validate_currency(currency)
    res = await session.execute(
        select(Wallet)
        .where(Wallet.user_id == user_id, Wallet.currency == spec.code)
        .order_by(Wallet.is_default.desc(), Wallet.created_at.asc())
    )
    wallet = res.scalars().first()
    if wallet is not None:
        return wallet
    return await create_wallet_for_user(
        session,
        user_id=user_id,
        currency=spec.code,
        label=f"{spec.code} Wallet",
        is_default=False,
    )


async def get_wallet_limit_usage(session: AsyncSession, wallet_id: uuid.UUID) -> tuple[int, int]:
    tz = ZoneInfo(get_settings().limit_timezone)
    local_now = datetime.now(UTC).astimezone(tz)
    day_start = local_now.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)
    month_start = local_now.replace(day=1, hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)
    outgoing_types = (
        TransactionType.TRANSFER.value,
        TransactionType.WITHDRAWAL.value,
        TransactionType.MERCHANT_PAYMENT.value,
        TransactionType.MERCHANT_SETTLEMENT.value,
        TransactionType.FX_SELL.value,
    )
    counted_statuses = (
        TransactionStatus.SUCCEEDED.value,
        TransactionStatus.PENDING.value,
        TransactionStatus.PROCESSING.value,
        TransactionStatus.UNKNOWN.value,
        TransactionStatus.PARTIALLY_REFUNDED.value,
    )
    net_expr = func.coalesce(
        func.sum(LedgerTransaction.amount_minor - LedgerTransaction.refunded_amount_minor),
        0,
    )
    daily_res = await session.execute(
        select(net_expr).where(
            LedgerTransaction.source_wallet_id == wallet_id,
            LedgerTransaction.tx_type.in_(outgoing_types),
            LedgerTransaction.status.in_(counted_statuses),
            LedgerTransaction.created_at >= day_start,
        )
    )
    monthly_res = await session.execute(
        select(net_expr).where(
            LedgerTransaction.source_wallet_id == wallet_id,
            LedgerTransaction.tx_type.in_(outgoing_types),
            LedgerTransaction.status.in_(counted_statuses),
            LedgerTransaction.created_at >= month_start,
        )
    )
    return int(daily_res.scalar_one()), int(monthly_res.scalar_one())


async def serialize_wallet(session: AsyncSession, wallet: Wallet) -> dict[str, Any]:
    res = await session.execute(
        select(LedgerAccount, WalletBalance)
        .join(WalletBalance, WalletBalance.account_id == LedgerAccount.id)
        .where(LedgerAccount.wallet_id == wallet.id)
    )
    available_minor = 0
    held_minor = 0
    available_account_id = None
    held_account_id = None
    for acct, bal in res.all():
        if acct.account_type == LedgerAccountType.WALLET_AVAILABLE.value:
            available_minor = bal.balance_minor
            available_account_id = str(acct.id)
        elif acct.account_type == LedgerAccountType.WALLET_HELD.value:
            held_minor = bal.balance_minor
            held_account_id = str(acct.id)

    total_minor = available_minor + held_minor
    limits = await session.get(TransactionLimit, wallet.id)
    daily_spent, monthly_spent = await get_wallet_limit_usage(session, wallet.id)
    as_of = datetime.now(UTC)

    return {
        "id": str(wallet.id),
        "wallet_reference": wallet.wallet_reference,
        "user_id": str(wallet.user_id),
        "currency": wallet.currency,
        "label": wallet.label,
        "is_default": wallet.is_default,
        "status": wallet.status,
        "frozen_reason": wallet.frozen_reason,
        "frozen_by": wallet.frozen_by,
        "available_balance_minor": available_minor,
        "held_balance_minor": held_minor,
        "total_balance_minor": total_minor,
        "ledger_balance_minor": total_minor,
        "as_of": as_of.isoformat(),
        "available_formatted": format_minor(available_minor, wallet.currency),
        "held_formatted": format_minor(held_minor, wallet.currency),
        "total_formatted": format_minor(total_minor, wallet.currency),
        "available_account_id": available_account_id,
        "held_account_id": held_account_id,
        "limits": {
            "per_transaction_limit_minor": limits.per_transaction_limit_minor if limits else 0,
            "daily_limit_minor": limits.daily_limit_minor if limits else 0,
            "monthly_limit_minor": limits.monthly_limit_minor if limits else 0,
            "require_step_up_above_minor": limits.require_step_up_above_minor if limits else 0,
            "daily_spent_minor": daily_spent,
            "monthly_spent_minor": monthly_spent,
            "remaining_daily_minor": max(0, limits.daily_limit_minor - daily_spent) if limits else 0,
            "remaining_monthly_minor": max(0, limits.monthly_limit_minor - monthly_spent) if limits else 0,
            "daily_spent_formatted": format_minor(daily_spent, wallet.currency),
            "monthly_spent_formatted": format_minor(monthly_spent, wallet.currency),
        },
        "created_at": wallet.created_at.isoformat(),
        "updated_at": wallet.updated_at.isoformat(),
    }


async def list_user_wallets(session: AsyncSession, user_id: uuid.UUID) -> list[dict[str, Any]]:
    res = await session.execute(
        select(Wallet)
        .where(Wallet.user_id == user_id)
        .order_by(Wallet.is_default.desc(), Wallet.created_at.asc())
    )
    wallets = res.scalars().all()
    return [await serialize_wallet(session, w) for w in wallets]


async def freeze_wallet(
    session: AsyncSession,
    *,
    wallet: Wallet,
    reason: str,
    actor_user_id: uuid.UUID,
    actor_role: str,
    frozen_by: WalletFrozenBy | None = None,
) -> Wallet:
    if wallet.status == WalletStatus.CLOSED.value:
        raise ConflictError("WALLET_CLOSED", "Closed wallets cannot be frozen.")
    resolved_frozen_by = frozen_by or (
        WalletFrozenBy.OWNER
        if wallet.user_id == actor_user_id and actor_role not in {r.value for r in ADMIN_ROLES}
        else WalletFrozenBy.ADMIN
    )
    prev = {"status": wallet.status, "frozen_reason": wallet.frozen_reason, "frozen_by": wallet.frozen_by}
    wallet.status = WalletStatus.FROZEN.value
    wallet.frozen_reason = reason.strip() or "Frozen by request"
    wallet.frozen_by = resolved_frozen_by.value
    wallet.updated_at = datetime.now(UTC)
    await session.flush()

    await record_audit_log(
        session,
        actor_user_id=actor_user_id,
        actor_role=actor_role,
        action="WALLET_FROZEN",
        target_type="WALLET",
        target_id=str(wallet.id),
        reason=wallet.frozen_reason,
        previous_state=prev,
        new_state={
            "status": wallet.status,
            "frozen_reason": wallet.frozen_reason,
            "frozen_by": wallet.frozen_by,
        },
    )
    return wallet


async def update_wallet_status(
    session: AsyncSession,
    *,
    wallet: Wallet,
    new_status: WalletStatus,
    reason: str,
    actor_user_id: uuid.UUID,
    actor_role: str,
    frozen_by: WalletFrozenBy | None = None,
) -> Wallet:
    prev = {"status": wallet.status, "frozen_reason": wallet.frozen_reason, "frozen_by": wallet.frozen_by}
    wallet.status = new_status.value
    if new_status == WalletStatus.ACTIVE:
        wallet.frozen_reason = None
        wallet.frozen_by = None
    else:
        wallet.frozen_reason = reason.strip()
        wallet.frozen_by = (
            frozen_by
            or (
                WalletFrozenBy.OWNER
                if wallet.user_id == actor_user_id and actor_role not in {r.value for r in ADMIN_ROLES}
                else WalletFrozenBy.ADMIN
            )
        ).value
    wallet.updated_at = datetime.now(UTC)
    await session.flush()

    await record_audit_log(
        session,
        actor_user_id=actor_user_id,
        actor_role=actor_role,
        action=f"WALLET_STATUS_{new_status.value}",
        target_type="WALLET",
        target_id=str(wallet.id),
        reason=reason,
        previous_state=prev,
        new_state={
            "status": wallet.status,
            "frozen_reason": wallet.frozen_reason,
            "frozen_by": wallet.frozen_by,
        },
    )
    return wallet


async def update_wallet_limits(
    session: AsyncSession,
    *,
    wallet: Wallet,
    per_transaction_limit_minor: int,
    daily_limit_minor: int,
    monthly_limit_minor: int,
    require_step_up_above_minor: int,
    actor_user_id: uuid.UUID,
    actor_role: str,
    max_allowed_ceiling_minor: int | None = None,
) -> TransactionLimit:
    if per_transaction_limit_minor <= 0 or daily_limit_minor < per_transaction_limit_minor or monthly_limit_minor < daily_limit_minor:
        raise ValidationError(
            "INVALID_LIMIT_HIERARCHY",
            "Limits must satisfy 0 < per_transaction <= daily <= monthly.",
        )
    if max_allowed_ceiling_minor is not None and monthly_limit_minor > max_allowed_ceiling_minor:
        raise ValidationError(
            "LIMIT_EXCEEDS_POLICY_CEILING",
            "Requested monthly limit exceeds customer self-service ceiling.",
        )

    limits = await session.get(TransactionLimit, wallet.id)
    if limits is None:
        limits = TransactionLimit(wallet_id=wallet.id)
        session.add(limits)

    prev = {
        "per_transaction_limit_minor": limits.per_transaction_limit_minor,
        "daily_limit_minor": limits.daily_limit_minor,
        "monthly_limit_minor": limits.monthly_limit_minor,
        "require_step_up_above_minor": limits.require_step_up_above_minor,
    }
    limits.per_transaction_limit_minor = per_transaction_limit_minor
    limits.daily_limit_minor = daily_limit_minor
    limits.monthly_limit_minor = monthly_limit_minor
    limits.require_step_up_above_minor = max(0, require_step_up_above_minor)
    limits.updated_at = datetime.now(UTC)
    await session.flush()

    await record_audit_log(
        session,
        actor_user_id=actor_user_id,
        actor_role=actor_role,
        action="WALLET_LIMITS_UPDATED",
        target_type="WALLET",
        target_id=str(wallet.id),
        reason="Transaction limits updated",
        previous_state=prev,
        new_state={
            "per_transaction_limit_minor": per_transaction_limit_minor,
            "daily_limit_minor": daily_limit_minor,
            "monthly_limit_minor": monthly_limit_minor,
            "require_step_up_above_minor": limits.require_step_up_above_minor,
        },
    )
    return limits


async def verify_wallet_integrity(session: AsyncSession, wallet: Wallet) -> dict[str, Any]:
    res = await session.execute(select(LedgerAccount).where(LedgerAccount.wallet_id == wallet.id))
    checks = []
    all_ok = True
    for acct in res.scalars().all():
        report = await verify_account_ledger_integrity(session, acct.id)
        report["account_type"] = acct.account_type
        checks.append(report)
        if not report["is_consistent"]:
            all_ok = False
    return {
        "wallet_id": str(wallet.id),
        "wallet_reference": wallet.wallet_reference,
        "currency": wallet.currency,
        "all_accounts_consistent": all_ok,
        "accounts": checks,
    }
