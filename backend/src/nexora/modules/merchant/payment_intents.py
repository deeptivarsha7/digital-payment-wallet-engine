import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Header, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.database import get_db, get_session_factory, run_with_deadlock_retry
from nexora.core.enums import (
    ADMIN_ROLES,
    EntryType,
    HoldStatus,
    LedgerAccountType,
    PaymentIntentStatus,
    TransactionStatus,
    TransactionType,
    WalletStatus,
)
from nexora.core.exceptions import AuthorizationError, ConflictError, NotFoundError, ValidationError
from nexora.core.money import StrictMoneyMinor, format_minor, resolve_minor_from_input, validate_currency
from nexora.core.rate_limit import rate_limiter
from nexora.modules.audit.service import record_audit_log
from nexora.modules.auth.dependencies import AuthContext, get_current_auth
from nexora.modules.auth.pin_service import require_payment_pin_if_enabled
from nexora.modules.fees.service import calculate_fee_for_operation
from nexora.modules.idempotency.service import acquire_idempotency, complete_idempotency
from nexora.modules.ledger.models import LedgerTransaction
from nexora.modules.ledger.service import (
    LedgerLeg,
    OutboxEventSpec,
    ensure_system_accounts,
    get_wallet_accounts,
    post_double_entry_transaction,
    transition_transaction_status,
)
from nexora.modules.merchant.models import Merchant, PaymentIntent
from nexora.modules.risk.service import evaluate_outgoing_risk
from nexora.modules.wallet.models import TransactionHold, Wallet
from nexora.modules.wallet.service import get_default_wallet_for_user, get_owned_wallet

payment_intents_router = APIRouter(prefix="/payment-intents", tags=["Merchant Payment Intents"])


class CreatePaymentIntentRequest(BaseModel):
    merchant_id: uuid.UUID
    amount_minor: StrictMoneyMinor | None = None
    amount: str | None = Field(default=None, min_length=1, max_length=32)
    currency: str = Field(default="INR", min_length=3, max_length=3)
    order_reference: str | None = Field(default=None, max_length=120)
    description: str | None = Field(default=None, max_length=255)
    expires_in_minutes: int = Field(default=60, ge=5, le=1440)


class AuthorizePaymentIntentRequest(BaseModel):
    source_wallet_id: uuid.UUID | None = None


class CancelPaymentIntentRequest(BaseModel):
    reason: str = Field(default="Cancelled by requester", min_length=3, max_length=255)


def serialize_payment_intent(pi: PaymentIntent, merchant: Merchant | None = None) -> dict[str, Any]:
    return {
        "id": str(pi.id),
        "reference": pi.reference,
        "merchant_id": str(pi.merchant_id),
        "merchant_code": merchant.merchant_code if merchant else None,
        "business_name": merchant.business_name if merchant else None,
        "merchant_wallet_id": str(pi.merchant_wallet_id),
        "customer_user_id": str(pi.customer_user_id) if pi.customer_user_id else None,
        "customer_wallet_id": str(pi.customer_wallet_id) if pi.customer_wallet_id else None,
        "hold_id": str(pi.hold_id) if pi.hold_id else None,
        "authorization_transaction_id": str(pi.authorization_transaction_id) if pi.authorization_transaction_id else None,
        "capture_transaction_id": str(pi.capture_transaction_id) if pi.capture_transaction_id else None,
        "amount_minor": pi.amount_minor,
        "amount_formatted": format_minor(pi.amount_minor, pi.currency),
        "fee_minor": pi.fee_minor,
        "fee_formatted": format_minor(pi.fee_minor, pi.currency),
        "fee_policy_version": pi.fee_policy_version,
        "currency": pi.currency,
        "order_reference": pi.order_reference,
        "description": pi.description,
        "status": pi.status,
        "expires_at": pi.expires_at.isoformat(),
        "authorized_at": pi.authorized_at.isoformat() if pi.authorized_at else None,
        "captured_at": pi.captured_at.isoformat() if pi.captured_at else None,
        "cancelled_at": pi.cancelled_at.isoformat() if pi.cancelled_at else None,
        "created_at": pi.created_at.isoformat(),
    }


@payment_intents_router.get("")
async def list_payment_intents(
    merchant_id: uuid.UUID | None = Query(default=None),
    status: PaymentIntentStatus | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(PaymentIntent)
    if auth.role in ADMIN_ROLES:
        if merchant_id is not None:
            stmt = stmt.where(PaymentIntent.merchant_id == merchant_id)
    else:
        my_merchants = list(
            (await db.execute(select(Merchant.id).where(Merchant.owner_user_id == auth.user.id))).scalars().all()
        )
        if merchant_id is not None:
            if merchant_id not in my_merchants:
                stmt = stmt.where(
                    PaymentIntent.merchant_id == merchant_id,
                    or_(
                        PaymentIntent.customer_user_id == auth.user.id,
                        PaymentIntent.status == PaymentIntentStatus.CREATED.value,
                    ),
                )
            else:
                stmt = stmt.where(PaymentIntent.merchant_id == merchant_id)
        else:
            stmt = stmt.where(
                or_(
                    PaymentIntent.customer_user_id == auth.user.id,
                    PaymentIntent.merchant_id.in_(my_merchants) if my_merchants else PaymentIntent.customer_user_id == auth.user.id,
                )
            )
    if status is not None:
        stmt = stmt.where(PaymentIntent.status == status.value)

    items = list((await db.execute(stmt.order_by(PaymentIntent.created_at.desc()).limit(limit))).scalars().all())
    m_ids = {pi.merchant_id for pi in items}
    m_map: dict[uuid.UUID, Merchant] = {}
    if m_ids:
        m_map = {m.id: m for m in (await db.execute(select(Merchant).where(Merchant.id.in_(m_ids)))).scalars().all()}
    return {"items": [serialize_payment_intent(pi, m_map.get(pi.merchant_id)) for pi in items]}


@payment_intents_router.get("/{intent_id}")
async def get_payment_intent(
    intent_id: uuid.UUID,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    pi = await db.get(PaymentIntent, intent_id)
    if pi is None:
        raise NotFoundError("PAYMENT_INTENT_NOT_FOUND", "Payment intent not found.")
    merchant = await db.get(Merchant, pi.merchant_id)
    is_merchant_owner = merchant is not None and merchant.owner_user_id == auth.user.id
    if (
        auth.role not in ADMIN_ROLES
        and not is_merchant_owner
        and pi.customer_user_id != auth.user.id
        and pi.status != PaymentIntentStatus.CREATED.value
    ):
        raise AuthorizationError("FORBIDDEN", "Not authorized to view this payment intent.")
    return serialize_payment_intent(pi, merchant)


@payment_intents_router.post("", status_code=201)
async def create_payment_intent(
    body: CreatePaymentIntentRequest,
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    await rate_limiter.check_and_increment(f"pi:create:{auth.user.id}", limit=60, window_seconds=60)
    spec = validate_currency(body.currency)
    amount_minor = resolve_minor_from_input(body.amount_minor, body.amount, spec.code)

    idem = await acquire_idempotency(
        db,
        user_id=auth.user.id,
        operation="PAYMENT_INTENT_CREATE",
        idempotency_key=idempotency_key,
        payload=body.model_dump(mode="json"),
    )
    if not idem.is_new and idem.replay_body is not None:
        return JSONResponse(status_code=idem.replay_status_code or 200, content={**idem.replay_body, "idempotent_replay": True})

    merchant = await db.get(Merchant, body.merchant_id)
    if merchant is None:
        raise NotFoundError("MERCHANT_NOT_FOUND", "Merchant not found.")
    if merchant.owner_user_id != auth.user.id and auth.role not in ADMIN_ROLES:
        raise AuthorizationError("FORBIDDEN", "Only the merchant owner can create payment intents.")
    if merchant.status != "ACTIVE":
        raise ConflictError("MERCHANT_SUSPENDED", "Suspended merchants cannot create checkout intents.")

    m_wallet = await db.get(Wallet, merchant.wallet_id)
    if m_wallet is None or m_wallet.currency != spec.code:
        raise ValidationError("CURRENCY_MISMATCH", "Merchant wallet currency does not match intent currency.")

    now = datetime.now(UTC)
    pi = PaymentIntent(
        reference=f"PI-{secrets.token_hex(6).upper()}",
        merchant_id=merchant.id,
        merchant_wallet_id=merchant.wallet_id,
        amount_minor=amount_minor,
        fee_minor=0,
        currency=spec.code,
        order_reference=body.order_reference.strip() if body.order_reference else None,
        description=body.description or f"Checkout intent for {merchant.business_name}",
        status=PaymentIntentStatus.CREATED.value,
        expires_at=now + timedelta(minutes=body.expires_in_minutes),
        created_at=now,
        updated_at=now,
    )
    db.add(pi)
    await db.flush()

    resp = {**serialize_payment_intent(pi, merchant), "idempotent_replay": False}
    await complete_idempotency(db, record_id=idem.record.id, resource_id=pi.id, status_code=201, response_body=resp)
    await db.commit()
    return JSONResponse(status_code=201, content=resp)


@payment_intents_router.post("/{intent_id}/authorize")
async def authorize_payment_intent(
    intent_id: uuid.UUID,
    body: AuthorizePaymentIntentRequest | None = None,
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
    auth: AuthContext = Depends(require_payment_pin_if_enabled),
):
    await rate_limiter.check_and_increment(f"pi:auth:{auth.user.id}", limit=60, window_seconds=60)
    factory = get_session_factory()
    req_body = body or AuthorizePaymentIntentRequest()

    async def _run() -> tuple[int, dict[str, Any]]:
        async with factory() as session:
            try:
                idem = await acquire_idempotency(
                    session,
                    user_id=auth.user.id,
                    operation="PAYMENT_INTENT_AUTHORIZE",
                    idempotency_key=idempotency_key,
                    payload={"intent_id": str(intent_id), "source_wallet_id": str(req_body.source_wallet_id) if req_body.source_wallet_id else None},
                )
                if not idem.is_new and idem.replay_body is not None:
                    await session.commit()
                    return idem.replay_status_code or 200, {**idem.replay_body, "idempotent_replay": True}

                pi = (
                    await session.execute(select(PaymentIntent).where(PaymentIntent.id == intent_id).with_for_update())
                ).scalar_one_or_none()
                if pi is None:
                    raise NotFoundError("PAYMENT_INTENT_NOT_FOUND", "Payment intent not found.")
                if pi.status != PaymentIntentStatus.CREATED.value:
                    raise ConflictError("INVALID_INTENT_STATE", f"Cannot authorize intent in status '{pi.status}'.")

                now = datetime.now(UTC)
                if pi.expires_at <= now:
                    pi.status = PaymentIntentStatus.EXPIRED.value
                    pi.updated_at = now
                    await session.flush()
                    raise ConflictError("PAYMENT_INTENT_EXPIRED", "Payment intent has expired.")

                merchant = await session.get(Merchant, pi.merchant_id)
                if merchant is None or merchant.status != "ACTIVE":
                    raise ConflictError("MERCHANT_SUSPENDED", "Merchant is unavailable.")
                if merchant.owner_user_id == auth.user.id:
                    raise ValidationError("SELF_MERCHANT_PAYMENT", "Cannot authorize your own merchant intent.")

                m_wallet = await session.get(Wallet, pi.merchant_wallet_id)
                if m_wallet is None or m_wallet.status != WalletStatus.ACTIVE.value:
                    raise ConflictError("MERCHANT_WALLET_UNAVAILABLE", "Merchant wallet cannot receive funds.")

                payer_wallet = (
                    await get_owned_wallet(session, wallet_id=req_body.source_wallet_id, user_id=auth.user.id)
                    if req_body.source_wallet_id
                    else await get_default_wallet_for_user(session, user_id=auth.user.id, currency=pi.currency)
                )
                if payer_wallet.currency != pi.currency:
                    raise ValidationError("CURRENCY_MISMATCH", f"Wallet currency {payer_wallet.currency} != {pi.currency}.")

                risk_res = await evaluate_outgoing_risk(
                    session,
                    user_id=auth.user.id,
                    wallet=payer_wallet,
                    operation="MERCHANT_PAYMENT",
                    amount_minor=pi.amount_minor,
                    currency=pi.currency,
                    destination_wallet_id=m_wallet.id,
                    step_up_verified=auth.step_up_verified,
                    enforce=True,
                )

                payer_avail, payer_held = await get_wallet_accounts(session, payer_wallet.id)
                auth_tx = await post_double_entry_transaction(
                    session,
                    tx_type=TransactionType.HOLD,
                    status=TransactionStatus.PENDING,
                    currency=pi.currency,
                    amount_minor=pi.amount_minor,
                    fee_minor=0,
                    legs=[
                        LedgerLeg(
                            account_id=payer_avail.id,
                            entry_type=EntryType.DEBIT,
                            amount_minor=pi.amount_minor,
                            description=f"Authorization hold for {pi.reference} ({merchant.business_name})",
                        ),
                        LedgerLeg(
                            account_id=payer_held.id,
                            entry_type=EntryType.CREDIT,
                            amount_minor=pi.amount_minor,
                            description=f"Held authorization {pi.reference}",
                        ),
                    ],
                    initiator_user_id=auth.user.id,
                    source_wallet_id=payer_wallet.id,
                    destination_wallet_id=m_wallet.id,
                    external_reference=f"{pi.reference}:AUTH",
                    category=merchant.category,
                    description=f"Hold authorization: {pi.description or merchant.business_name}",
                    metadata={"payment_intent_id": str(pi.id), "risk_assessment_id": str(risk_res.assessment.id)},
                    actor_id=auth.user.id,
                    transition_reason="Customer authorized merchant hold",
                )
                risk_res.assessment.transaction_id = auth_tx.id

                hold = TransactionHold(
                    wallet_id=payer_wallet.id,
                    transaction_id=auth_tx.id,
                    amount_minor=pi.amount_minor,
                    currency=pi.currency,
                    status=HoldStatus.ACTIVE.value,
                    reason=f"Authorized merchant intent {pi.reference}",
                    expires_at=pi.expires_at,
                )
                session.add(hold)
                await session.flush()

                pi.customer_user_id = auth.user.id
                pi.customer_wallet_id = payer_wallet.id
                pi.hold_id = hold.id
                pi.authorization_transaction_id = auth_tx.id
                pi.status = PaymentIntentStatus.AUTHORIZED.value
                pi.authorized_at = now
                pi.updated_at = now
                await session.flush()

                resp = {**serialize_payment_intent(pi, merchant), "idempotent_replay": False}
                await complete_idempotency(
                    session, record_id=idem.record.id, resource_id=pi.id, status_code=200, response_body=resp
                )
                await session.commit()
                return 200, resp
            except Exception:
                await session.rollback()
                raise

    code, payload = await run_with_deadlock_retry(_run)
    return JSONResponse(status_code=code, content=payload)


@payment_intents_router.post("/{intent_id}/capture")
async def capture_payment_intent(
    intent_id: uuid.UUID,
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
    auth: AuthContext = Depends(get_current_auth),
):
    await rate_limiter.check_and_increment(f"pi:capture:{auth.user.id}", limit=60, window_seconds=60)
    factory = get_session_factory()

    async def _run() -> tuple[int, dict[str, Any]]:
        async with factory() as session:
            try:
                idem = await acquire_idempotency(
                    session,
                    user_id=auth.user.id,
                    operation="PAYMENT_INTENT_CAPTURE",
                    idempotency_key=idempotency_key,
                    payload={"intent_id": str(intent_id)},
                )
                if not idem.is_new and idem.replay_body is not None:
                    await session.commit()
                    return idem.replay_status_code or 200, {**idem.replay_body, "idempotent_replay": True}

                pi = (
                    await session.execute(select(PaymentIntent).where(PaymentIntent.id == intent_id).with_for_update())
                ).scalar_one_or_none()
                if pi is None:
                    raise NotFoundError("PAYMENT_INTENT_NOT_FOUND", "Payment intent not found.")
                merchant = await session.get(Merchant, pi.merchant_id)
                if merchant is None:
                    raise NotFoundError("MERCHANT_NOT_FOUND", "Merchant not found.")
                if merchant.owner_user_id != auth.user.id and auth.role not in ADMIN_ROLES:
                    raise AuthorizationError("FORBIDDEN", "Only the merchant owner or admin can capture payment intents.")
                if pi.status != PaymentIntentStatus.AUTHORIZED.value:
                    raise ConflictError("INVALID_INTENT_STATE", f"Cannot capture intent in status '{pi.status}'.")
                if not pi.customer_wallet_id or not pi.hold_id or not pi.authorization_transaction_id:
                    raise ConflictError("INTENT_MISSING_AUTHORIZATION", "Authorization records are missing.")

                now = datetime.now(UTC)
                if pi.expires_at <= now:
                    raise ConflictError("PAYMENT_INTENT_EXPIRED", "Authorization expired; cancel intent to release hold.")

                hold = (
                    await session.execute(select(TransactionHold).where(TransactionHold.id == pi.hold_id).with_for_update())
                ).scalar_one_or_none()
                auth_tx = (
                    await session.execute(
                        select(LedgerTransaction).where(LedgerTransaction.id == pi.authorization_transaction_id).with_for_update()
                    )
                ).scalar_one_or_none()
                if hold is None or hold.status != HoldStatus.ACTIVE.value or auth_tx is None:
                    raise ConflictError("HOLD_NOT_ACTIVE", "Underlying authorization hold is no longer active.")

                m_wallet = await session.get(Wallet, pi.merchant_wallet_id)
                if m_wallet is None or m_wallet.status != WalletStatus.ACTIVE.value:
                    raise ConflictError("MERCHANT_WALLET_UNAVAILABLE", "Merchant wallet is unavailable.")

                fee_minor, fee_policy_version = await calculate_fee_for_operation(
                    session, operation_type="MERCHANT_PAYMENT", currency=pi.currency, amount_minor=pi.amount_minor
                )
                net_merchant_minor = pi.amount_minor - fee_minor

                _, payer_held = await get_wallet_accounts(session, pi.customer_wallet_id)
                merch_avail, _ = await get_wallet_accounts(session, pi.merchant_wallet_id)
                legs: list[LedgerLeg] = [
                    LedgerLeg(
                        account_id=payer_held.id,
                        entry_type=EntryType.DEBIT,
                        amount_minor=pi.amount_minor,
                        description=f"Capture authorized hold for {pi.reference}",
                    ),
                    LedgerLeg(
                        account_id=merch_avail.id,
                        entry_type=EntryType.CREDIT,
                        amount_minor=net_merchant_minor,
                        description=f"Captured merchant payment {pi.reference}",
                    ),
                ]
                if fee_minor > 0:
                    sys_accts = await ensure_system_accounts(session, pi.currency, shard_key=pi.merchant_wallet_id)
                    legs.append(
                        LedgerLeg(
                            account_id=sys_accts[LedgerAccountType.SYSTEM_FEE_REVENUE].id,
                            entry_type=EntryType.CREDIT,
                            amount_minor=fee_minor,
                            description=f"Merchant platform fee (v{fee_policy_version}, {pi.reference})",
                        )
                    )

                await transition_transaction_status(
                    session,
                    transaction=auth_tx,
                    to_status=TransactionStatus.SUCCEEDED,
                    reason=f"Hold captured for payment intent {pi.reference}",
                    actor_id=auth.user.id,
                )
                capture_tx = await post_double_entry_transaction(
                    session,
                    tx_type=TransactionType.HOLD_CAPTURE,
                    status=TransactionStatus.SUCCEEDED,
                    currency=pi.currency,
                    amount_minor=net_merchant_minor,
                    fee_minor=fee_minor,
                    legs=legs,
                    initiator_user_id=pi.customer_user_id,
                    source_wallet_id=pi.customer_wallet_id,
                    destination_wallet_id=pi.merchant_wallet_id,
                    related_transaction_id=auth_tx.id,
                    external_reference=f"{pi.reference}:CAPTURE",
                    category=merchant.category,
                    description=f"Captured: {pi.description or merchant.business_name}",
                    metadata={
                        "payment_intent_id": str(pi.id),
                        "gross_amount_minor": pi.amount_minor,
                        "fee_minor": fee_minor,
                        "fee_policy_version": fee_policy_version,
                    },
                    actor_id=auth.user.id,
                    transition_reason="Payment intent captured into merchant wallet",
                    outbox_spec=OutboxEventSpec(
                        aggregate_type="PAYMENT_INTENT",
                        event_type="PAYMENT_INTENT_CAPTURED",
                        topic="nexora.events.merchants",
                        partition_key=str(merchant.id),
                        payload={
                            "payment_intent_id": str(pi.id),
                            "merchant_id": str(merchant.id),
                            "merchant_owner_user_id": str(merchant.owner_user_id),
                            "payer_user_id": str(pi.customer_user_id),
                            "amount_formatted": format_minor(pi.amount_minor, pi.currency),
                        },
                    ),
                )
                hold.status = HoldStatus.CAPTURED.value
                hold.updated_at = now
                pi.fee_minor = fee_minor
                pi.fee_policy_version = fee_policy_version or None
                pi.capture_transaction_id = capture_tx.id
                pi.status = PaymentIntentStatus.CAPTURED.value
                pi.captured_at = now
                pi.updated_at = now
                await session.flush()

                resp = {**serialize_payment_intent(pi, merchant), "idempotent_replay": False}
                await complete_idempotency(
                    session, record_id=idem.record.id, resource_id=pi.id, status_code=200, response_body=resp
                )
                await session.commit()
                return 200, resp
            except Exception:
                await session.rollback()
                raise

    code, payload = await run_with_deadlock_retry(_run)
    return JSONResponse(status_code=code, content=payload)


@payment_intents_router.post("/{intent_id}/cancel")
async def cancel_payment_intent(
    intent_id: uuid.UUID,
    body: CancelPaymentIntentRequest | None = None,
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
    auth: AuthContext = Depends(get_current_auth),
):
    req_body = body or CancelPaymentIntentRequest()
    factory = get_session_factory()

    async def _run() -> tuple[int, dict[str, Any]]:
        async with factory() as session:
            try:
                idem = await acquire_idempotency(
                    session,
                    user_id=auth.user.id,
                    operation="PAYMENT_INTENT_CANCEL",
                    idempotency_key=idempotency_key,
                    payload={"intent_id": str(intent_id), "reason": req_body.reason},
                )
                if not idem.is_new and idem.replay_body is not None:
                    await session.commit()
                    return idem.replay_status_code or 200, {**idem.replay_body, "idempotent_replay": True}

                pi = (
                    await session.execute(select(PaymentIntent).where(PaymentIntent.id == intent_id).with_for_update())
                ).scalar_one_or_none()
                if pi is None:
                    raise NotFoundError("PAYMENT_INTENT_NOT_FOUND", "Payment intent not found.")
                merchant = await session.get(Merchant, pi.merchant_id)
                is_merchant_owner = merchant is not None and merchant.owner_user_id == auth.user.id
                if auth.role not in ADMIN_ROLES and not is_merchant_owner and pi.customer_user_id != auth.user.id:
                    raise AuthorizationError("FORBIDDEN", "Not authorized to cancel this payment intent.")
                if pi.status not in (PaymentIntentStatus.CREATED.value, PaymentIntentStatus.AUTHORIZED.value):
                    raise ConflictError("INVALID_INTENT_STATE", f"Cannot cancel intent in status '{pi.status}'.")

                now = datetime.now(UTC)
                if pi.status == PaymentIntentStatus.AUTHORIZED.value and pi.customer_wallet_id and pi.hold_id and pi.authorization_transaction_id:
                    hold = (
                        await session.execute(
                            select(TransactionHold).where(TransactionHold.id == pi.hold_id).with_for_update()
                        )
                    ).scalar_one_or_none()
                    auth_tx = (
                        await session.execute(
                            select(LedgerTransaction)
                            .where(LedgerTransaction.id == pi.authorization_transaction_id)
                            .with_for_update()
                        )
                    ).scalar_one_or_none()
                    if hold is not None and hold.status == HoldStatus.ACTIVE.value and auth_tx is not None:
                        payer_avail, payer_held = await get_wallet_accounts(session, pi.customer_wallet_id)
                        await transition_transaction_status(
                            session,
                            transaction=auth_tx,
                            to_status=TransactionStatus.CANCELLED,
                            reason=req_body.reason,
                            actor_id=auth.user.id,
                        )
                        await post_double_entry_transaction(
                            session,
                            tx_type=TransactionType.HOLD_RELEASE,
                            status=TransactionStatus.SUCCEEDED,
                            currency=pi.currency,
                            amount_minor=pi.amount_minor,
                            fee_minor=0,
                            legs=[
                                LedgerLeg(
                                    account_id=payer_held.id,
                                    entry_type=EntryType.DEBIT,
                                    amount_minor=pi.amount_minor,
                                    description=f"Release cancelled hold {pi.reference}",
                                ),
                                LedgerLeg(
                                    account_id=payer_avail.id,
                                    entry_type=EntryType.CREDIT,
                                    amount_minor=pi.amount_minor,
                                    description=f"Restored funds from {pi.reference}",
                                ),
                            ],
                            initiator_user_id=auth.user.id,
                            source_wallet_id=pi.customer_wallet_id,
                            related_transaction_id=auth_tx.id,
                            external_reference=f"{pi.reference}:RELEASE",
                            category=merchant.category if merchant else "MERCHANT_RETAIL",
                            description=f"Released hold: {req_body.reason}",
                            metadata={"payment_intent_id": str(pi.id)},
                            actor_id=auth.user.id,
                            transition_reason=req_body.reason,
                        )
                        hold.status = HoldStatus.RELEASED.value
                        hold.updated_at = now

                pi.status = PaymentIntentStatus.CANCELLED.value
                pi.cancelled_at = now
                pi.updated_at = now
                await session.flush()

                await record_audit_log(
                    session,
                    actor_user_id=auth.user.id,
                    actor_role=auth.role.value,
                    action="PAYMENT_INTENT_CANCELLED",
                    target_type="PAYMENT_INTENT",
                    target_id=str(pi.id),
                    reason=req_body.reason,
                    new_state={"status": pi.status},
                )
                resp = {**serialize_payment_intent(pi, merchant), "idempotent_replay": False}
                await complete_idempotency(
                    session, record_id=idem.record.id, resource_id=pi.id, status_code=200, response_body=resp
                )
                await session.commit()
                return 200, resp
            except Exception:
                await session.rollback()
                raise

    code, payload = await run_with_deadlock_retry(_run)
    return JSONResponse(status_code=code, content=payload)
