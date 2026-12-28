import uuid

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.database import get_db
from nexora.core.enums import WalletFrozenBy, WalletStatus
from nexora.core.exceptions import AuthorizationError, ConflictError, RiskRejectedError
from nexora.core.money import StrictMoneyMinor, StrictNonNegMoneyMinor, validate_currency
from nexora.modules.auth.dependencies import AuthContext, get_current_auth
from nexora.modules.wallet.models import Wallet
from nexora.modules.wallet.service import (
    create_wallet_for_user,
    freeze_wallet,
    get_owned_wallet,
    list_user_wallets,
    serialize_wallet,
    update_wallet_limits,
    update_wallet_status,
    verify_wallet_integrity,
)

router = APIRouter(prefix="/wallets", tags=["Wallets"])


class CreateWalletRequest(BaseModel):
    currency: str = Field(min_length=3, max_length=3)
    label: str = Field(min_length=1, max_length=60)


class FreezeWalletRequest(BaseModel):
    reason: str = Field(default="User requested wallet freeze", min_length=3, max_length=255)


class UpdateLimitsRequest(BaseModel):
    per_transaction_limit_minor: StrictMoneyMinor
    daily_limit_minor: StrictMoneyMinor
    monthly_limit_minor: StrictMoneyMinor
    require_step_up_above_minor: StrictNonNegMoneyMinor


class RenameWalletRequest(BaseModel):
    label: str = Field(min_length=1, max_length=60)


@router.get("")
async def get_my_wallets(
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    items = await list_user_wallets(db, auth.user.id)
    return {"items": items}


@router.post("", status_code=201)
async def create_wallet(
    body: CreateWalletRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    wallet = await create_wallet_for_user(
        db,
        user_id=auth.user.id,
        currency=body.currency,
        label=body.label,
        is_default=False,
    )
    await db.commit()
    return await serialize_wallet(db, wallet)


@router.get("/{wallet_id}/balance")
async def get_wallet_balance(
    wallet_id: uuid.UUID,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    wallet = await get_owned_wallet(db, wallet_id=wallet_id, user_id=auth.user.id)
    return await serialize_wallet(db, wallet)


@router.patch("/{wallet_id}")
async def rename_my_wallet(
    wallet_id: uuid.UUID,
    body: RenameWalletRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    wallet = await get_owned_wallet(db, wallet_id=wallet_id, user_id=auth.user.id)
    clean_label = body.label.strip()
    dup = (
        await db.execute(
            select(Wallet).where(
                Wallet.user_id == auth.user.id,
                Wallet.currency == wallet.currency,
                Wallet.label == clean_label,
                Wallet.id != wallet.id,
            )
        )
    ).scalar_one_or_none()
    if dup is not None:
        raise ConflictError("WALLET_ALREADY_EXISTS", f"Another {wallet.currency} wallet is already named '{clean_label}'.")
    wallet.label = clean_label
    await db.commit()
    return await serialize_wallet(db, wallet)


@router.post("/{wallet_id}/freeze")
async def freeze_my_wallet(
    wallet_id: uuid.UUID,
    body: FreezeWalletRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    wallet = await get_owned_wallet(db, wallet_id=wallet_id, user_id=auth.user.id)
    await freeze_wallet(
        db,
        wallet=wallet,
        reason=body.reason,
        actor_user_id=auth.user.id,
        actor_role=auth.user.role,
    )
    await db.commit()
    return await serialize_wallet(db, wallet)


@router.post("/{wallet_id}/unfreeze")
async def unfreeze_my_wallet(
    wallet_id: uuid.UUID,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    wallet = await get_owned_wallet(db, wallet_id=wallet_id, user_id=auth.user.id)
    if wallet.status == WalletStatus.ACTIVE.value:
        return await serialize_wallet(db, wallet)
    if wallet.status == WalletStatus.REVIEW.value:
        raise AuthorizationError("ADMIN_REVIEW_REQUIRED", "Wallets under compliance review cannot be self-unfrozen.")
    if wallet.status == WalletStatus.SUSPENDED.value:
        raise AuthorizationError("ADMIN_UNFREEZE_REQUIRED", "Suspended wallets require administrator review.")
    if wallet.frozen_by in (WalletFrozenBy.ADMIN.value, WalletFrozenBy.SYSTEM.value):
        raise AuthorizationError("ADMIN_UNFREEZE_REQUIRED", "Compliance or admin-frozen wallets require administrator approval.")
    if not auth.step_up_verified:
        raise RiskRejectedError(
            code="RISK_REQUIRE_STEP_UP_AUTH",
            message="Step-up authentication is required to unfreeze a wallet.",
            decision="REQUIRE_STEP_UP_AUTH",
            reason_codes=["WALLET_UNFREEZE_STEP_UP"],
        )
    await update_wallet_status(
        db,
        wallet=wallet,
        new_status=WalletStatus.ACTIVE,
        reason="Unfrozen by owner after step-up authentication",
        actor_user_id=auth.user.id,
        actor_role=auth.user.role,
    )
    await db.commit()
    return await serialize_wallet(db, wallet)


@router.put("/{wallet_id}/limits")
async def update_my_wallet_limits(
    wallet_id: uuid.UUID,
    body: UpdateLimitsRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    wallet = await get_owned_wallet(db, wallet_id=wallet_id, user_id=auth.user.id)
    spec = validate_currency(wallet.currency)
    # Self-service ceiling: 5,000,000 major units per month
    ceiling = 5_000_000 * (10**spec.minor_unit_digits)
    await update_wallet_limits(
        db,
        wallet=wallet,
        per_transaction_limit_minor=body.per_transaction_limit_minor,
        daily_limit_minor=body.daily_limit_minor,
        monthly_limit_minor=body.monthly_limit_minor,
        require_step_up_above_minor=body.require_step_up_above_minor,
        actor_user_id=auth.user.id,
        actor_role=auth.user.role,
        max_allowed_ceiling_minor=ceiling,
    )
    await db.commit()
    return await serialize_wallet(db, wallet)


@router.get("/{wallet_id}/verify-ledger")
async def verify_my_wallet_ledger(
    wallet_id: uuid.UUID,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    wallet = await get_owned_wallet(db, wallet_id=wallet_id, user_id=auth.user.id)
    return await verify_wallet_integrity(db, wallet)
