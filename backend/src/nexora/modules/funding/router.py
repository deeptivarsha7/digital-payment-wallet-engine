import secrets
import uuid

from fastapi import APIRouter, Depends, Header
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.database import get_db
from nexora.core.enums import (
    PaymentMethodType,
    ProviderSimMode,
    SpendingCategory,
    TransactionStatus,
    TransactionType,
    WalletStatus,
)
from nexora.core.exceptions import ConflictError, NotFoundError
from nexora.core.money import format_minor, validate_currency, validate_positive_minor
from nexora.modules.auth.dependencies import AuthContext, get_current_auth
from nexora.modules.funding.models import PaymentMethod
from nexora.modules.idempotency.service import acquire_idempotency, complete_idempotency
from nexora.modules.ledger.service import create_pending_transaction
from nexora.modules.provider_sim.jobs import enqueue_scheduled_job
from nexora.modules.provider_sim.service import (
    build_signed_webhook,
    generate_provider_ref,
    process_verified_provider_webhook,
    register_provider_operation,
)
from nexora.modules.wallet.service import get_default_wallet_for_user, get_owned_wallet

router = APIRouter(prefix="/funding", tags=["Funding & Payment Methods"])


class CreatePaymentMethodRequest(BaseModel):
    method_type: PaymentMethodType
    label: str = Field(min_length=2, max_length=100)
    masked_identifier: str = Field(min_length=4, max_length=64)
    make_default: bool = False


class FundingRequest(BaseModel):
    wallet_id: uuid.UUID | None = None
    payment_method_id: uuid.UUID | None = None
    amount_minor: int = Field(gt=0)
    currency: str = Field(default="INR", min_length=3, max_length=3)
    method_type: PaymentMethodType = PaymentMethodType.BANK_ACCOUNT
    sim_mode: ProviderSimMode = ProviderSimMode.SUCCESS
    description: str | None = Field(default=None, max_length=255)


@router.get("/payment-methods")
async def list_payment_methods(
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    res = await db.execute(
        select(PaymentMethod)
        .where(PaymentMethod.user_id == auth.user.id)
        .order_by(PaymentMethod.is_default.desc(), PaymentMethod.created_at.desc())
    )
    return {
        "items": [
            {
                "id": str(pm.id),
                "method_type": pm.method_type,
                "label": pm.label,
                "masked_identifier": pm.masked_identifier,
                "is_verified": pm.is_verified,
                "is_default": pm.is_default,
                "created_at": pm.created_at.isoformat(),
            }
            for pm in res.scalars().all()
        ]
    }


@router.post("/payment-methods", status_code=201)
async def add_payment_method(
    body: CreatePaymentMethodRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    existing_res = await db.execute(
        select(PaymentMethod).where(PaymentMethod.user_id == auth.user.id)
    )
    existing = existing_res.scalars().all()
    should_be_default = body.make_default or not any(p.is_default for p in existing)
    if should_be_default and existing:
        await db.execute(
            update(PaymentMethod)
            .where(PaymentMethod.user_id == auth.user.id, PaymentMethod.is_default.is_(True))
            .values(is_default=False)
        )
        await db.flush()

    pm = PaymentMethod(
        user_id=auth.user.id,
        method_type=body.method_type.value,
        label=body.label.strip(),
        masked_identifier=body.masked_identifier.strip(),
        provider_token=f"tok_sim_{secrets.token_hex(12)}",
        is_verified=True,
        is_default=should_be_default,
    )
    db.add(pm)
    await db.commit()
    return {
        "id": str(pm.id),
        "method_type": pm.method_type,
        "label": pm.label,
        "masked_identifier": pm.masked_identifier,
        "is_verified": pm.is_verified,
        "is_default": pm.is_default,
        "created_at": pm.created_at.isoformat(),
    }


@router.post("/payment-methods/{method_id}/default")
async def set_default_payment_method(
    method_id: uuid.UUID,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    pm = await db.get(PaymentMethod, method_id)
    if pm is None or pm.user_id != auth.user.id:
        raise NotFoundError("PAYMENT_METHOD_NOT_FOUND", "Payment method not found.")
    await db.execute(
        update(PaymentMethod)
        .where(PaymentMethod.user_id == auth.user.id, PaymentMethod.is_default.is_(True))
        .values(is_default=False)
    )
    await db.flush()
    pm.is_default = True
    await db.commit()
    return {"id": str(pm.id), "is_default": True}


@router.delete("/payment-methods/{method_id}")
async def remove_payment_method(
    method_id: uuid.UUID,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    pm = await db.get(PaymentMethod, method_id)
    if pm is None or pm.user_id != auth.user.id:
        raise NotFoundError("PAYMENT_METHOD_NOT_FOUND", "Payment method not found.")
    was_default = pm.is_default
    await db.delete(pm)
    await db.flush()
    if was_default:
        next_pm = (
            await db.execute(
                select(PaymentMethod)
                .where(PaymentMethod.user_id == auth.user.id)
                .order_by(PaymentMethod.created_at.desc())
            )
        ).scalars().first()
        if next_pm is not None:
            next_pm.is_default = True
    await db.commit()
    return {"status": "deleted", "id": str(method_id)}


@router.post("", status_code=201)
async def initiate_funding(
    body: FundingRequest,
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    spec = validate_currency(body.currency)
    validate_positive_minor(body.amount_minor)

    idem = await acquire_idempotency(
        db,
        user_id=auth.user.id,
        operation="WALLET_FUNDING",
        idempotency_key=idempotency_key,
        payload=body.model_dump(mode="json"),
    )
    if not idem.is_new and idem.replay_body is not None:
        return JSONResponse(
            status_code=idem.replay_status_code or 200,
            content={**idem.replay_body, "idempotent_replay": True},
        )

    if body.wallet_id:
        wallet = await get_owned_wallet(db, wallet_id=body.wallet_id, user_id=auth.user.id)
    else:
        wallet = await get_default_wallet_for_user(db, user_id=auth.user.id, currency=spec.code)

    if wallet.status in (WalletStatus.SUSPENDED.value, WalletStatus.CLOSED.value):
        raise ConflictError("WALLET_UNAVAILABLE", f"Cannot fund wallet in status {wallet.status}.")

    method_label = body.method_type.value
    if body.payment_method_id:
        pm = await db.get(PaymentMethod, body.payment_method_id)
        if pm is None or pm.user_id != auth.user.id:
            raise NotFoundError("PAYMENT_METHOD_NOT_FOUND", "Payment method not found.")
        method_label = f"{pm.label} ({pm.masked_identifier})"
    else:
        pm_default = (
            await db.execute(
                select(PaymentMethod)
                .where(PaymentMethod.user_id == auth.user.id, PaymentMethod.method_type == body.method_type.value)
                .order_by(PaymentMethod.is_default.desc(), PaymentMethod.created_at.desc())
            )
        ).scalars().first()
        if pm_default is not None:
            method_label = f"{pm_default.label} ({pm_default.masked_identifier})"

    provider_ref = generate_provider_ref("FND")
    initial_status = (
        TransactionStatus.UNKNOWN
        if body.sim_mode in (ProviderSimMode.TIMEOUT, ProviderSimMode.UNAVAILABLE, ProviderSimMode.UNKNOWN)
        else TransactionStatus.PENDING
    )

    tx = await create_pending_transaction(
        db,
        tx_type=TransactionType.FUNDING,
        status=initial_status,
        currency=spec.code,
        amount_minor=body.amount_minor,
        initiator_user_id=auth.user.id,
        destination_wallet_id=wallet.id,
        external_reference=provider_ref,
        category=SpendingCategory.FUNDING.value,
        description=body.description or f"Add money via {method_label}",
        metadata={
            "method_type": body.method_type.value,
            "method_label": method_label,
            "sim_mode": body.sim_mode.value,
        },
        reason=f"Funding initiated ({body.sim_mode.value})",
    )

    await register_provider_operation(
        db,
        provider_reference=provider_ref,
        operation_type="FUNDING",
        internal_transaction_id=tx.id,
        amount_minor=body.amount_minor,
        currency=spec.code,
        sim_mode=body.sim_mode,
    )

    if body.sim_mode in (ProviderSimMode.SUCCESS, ProviderSimMode.FAIL, ProviderSimMode.DUPLICATE_WEBHOOK):
        reported = "FAILED" if body.sim_mode == ProviderSimMode.FAIL else "SUCCEEDED"
        raw_body, headers = build_signed_webhook(
            provider_event_id=f"evt-{secrets.token_hex(8)}",
            provider_reference=provider_ref,
            event_type=f"FUNDING_{reported}",
            operation_type="FUNDING",
            amount_minor=body.amount_minor,
            currency=spec.code,
            status=reported,
            failure_reason="SIMULATED_BANK_DECLINE" if reported == "FAILED" else None,
        )
        await process_verified_provider_webhook(
            db,
            raw_body=raw_body,
            timestamp_header=headers["X-Nexora-Timestamp"],
            signature_header=headers["X-Nexora-Signature"],
        )
        if body.sim_mode == ProviderSimMode.DUPLICATE_WEBHOOK:
            await process_verified_provider_webhook(
                db,
                raw_body=raw_body,
                timestamp_header=headers["X-Nexora-Timestamp"],
                signature_header=headers["X-Nexora-Signature"],
            )

    await db.refresh(tx)
    resp = {
        "transaction_id": str(tx.id),
        "reference": tx.reference,
        "provider_reference": provider_ref,
        "wallet_id": str(wallet.id),
        "currency": tx.currency,
        "amount_minor": tx.amount_minor,
        "amount_formatted": format_minor(tx.amount_minor, tx.currency),
        "status": tx.status,
        "sim_mode": body.sim_mode.value,
        "created_at": tx.created_at.isoformat(),
        "idempotent_replay": False,
    }
    await complete_idempotency(
        db,
        record_id=idem.record.id,
        resource_id=tx.id,
        status_code=201,
        response_body=resp,
    )
    if body.sim_mode == ProviderSimMode.DELAYED:
        enqueue_scheduled_job(
            db,
            job_type="DELAYED_FUNDING_WEBHOOK",
            aggregate_id=provider_ref,
            payload={
                "provider_reference": provider_ref,
                "amount_minor": body.amount_minor,
                "currency": spec.code,
                "status": "SUCCEEDED",
                "event_type": "FUNDING_SUCCEEDED",
                "operation_type": "FUNDING",
            },
            delay_seconds=1.5,
        )

    await db.commit()
    return JSONResponse(status_code=201, content=resp)
