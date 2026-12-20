import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.database import get_db
from nexora.core.enums import PaymentRequestStatus
from nexora.core.exceptions import AuthorizationError, ConflictError, NotFoundError, ValidationError
from nexora.core.money import format_minor, validate_currency, validate_positive_minor
from nexora.modules.auth.dependencies import AuthContext, get_current_auth
from nexora.modules.ledger.service import append_outbox_event, generate_reference
from nexora.modules.payment_request.models import PaymentRequest
from nexora.modules.transfer.service import execute_p2p_transfer
from nexora.modules.user.models import User
from nexora.modules.wallet.service import get_default_wallet_for_user

router = APIRouter(prefix="/payment-requests", tags=["Payment Requests"])


class CreatePaymentRequestBody(BaseModel):
    payer_id: uuid.UUID | None = None
    payer_email: EmailStr | None = None
    amount_minor: int = Field(gt=0)
    currency: str = Field(default="INR", min_length=3, max_length=3)
    description: str | None = Field(default=None, max_length=255)
    expires_in_hours: int = Field(default=72, ge=1, le=720)


def _serialize_pr(pr: PaymentRequest, users_map: dict[uuid.UUID, User]) -> dict:
    req_u = users_map.get(pr.requester_user_id)
    pay_u = users_map.get(pr.payer_user_id)
    return {
        "id": str(pr.id),
        "reference": pr.reference,
        "requester_user_id": str(pr.requester_user_id),
        "requester_name": req_u.full_name if req_u else None,
        "requester_email": req_u.email if req_u else None,
        "payer_user_id": str(pr.payer_user_id),
        "payer_name": pay_u.full_name if pay_u else None,
        "payer_email": pay_u.email if pay_u else None,
        "amount_minor": pr.amount_minor,
        "amount_formatted": format_minor(pr.amount_minor, pr.currency),
        "currency": pr.currency,
        "description": pr.description,
        "status": pr.status,
        "linked_transaction_id": str(pr.linked_transaction_id) if pr.linked_transaction_id else None,
        "expires_at": pr.expires_at.isoformat(),
        "created_at": pr.created_at.isoformat(),
    }


@router.get("")
async def list_payment_requests(
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    res = await db.execute(
        select(PaymentRequest)
        .where(
            or_(
                PaymentRequest.requester_user_id == auth.user.id,
                PaymentRequest.payer_user_id == auth.user.id,
            )
        )
        .order_by(PaymentRequest.created_at.desc())
        .limit(100)
    )
    items = res.scalars().all()
    user_ids = {p.requester_user_id for p in items} | {p.payer_user_id for p in items}
    users_map: dict[uuid.UUID, User] = {}
    if user_ids:
        u_res = await db.execute(select(User).where(User.id.in_(user_ids)))
        users_map = {u.id: u for u in u_res.scalars().all()}
    return {"items": [_serialize_pr(p, users_map) for p in items]}


@router.post("", status_code=201)
async def create_payment_request(
    body: CreatePaymentRequestBody,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    spec = validate_currency(body.currency)
    validate_positive_minor(body.amount_minor)

    if body.payer_id:
        payer = await db.get(User, body.payer_id)
    elif body.payer_email:
        res = await db.execute(select(User).where(User.email == body.payer_email.strip().lower()))
        payer = res.scalar_one_or_none()
    else:
        raise ValidationError("PAYER_REQUIRED", "Specify payer_id or payer_email.")

    if payer is None:
        raise NotFoundError("PAYER_NOT_FOUND", "Payer user not found.")
    if payer.id == auth.user.id:
        raise ValidationError("SELF_REQUEST_INVALID", "Cannot request money from yourself.")

    requester_wallet = await get_default_wallet_for_user(db, user_id=auth.user.id, currency=spec.code)
    now = datetime.now(UTC)
    pr = PaymentRequest(
        reference=generate_reference("PRQ"),
        requester_user_id=auth.user.id,
        payer_user_id=payer.id,
        requester_wallet_id=requester_wallet.id,
        amount_minor=body.amount_minor,
        currency=spec.code,
        description=body.description or f"Payment request from {auth.user.full_name}",
        status=PaymentRequestStatus.PENDING.value,
        expires_at=now + timedelta(hours=body.expires_in_hours),
    )
    db.add(pr)
    await db.flush()

    append_outbox_event(
        db,
        aggregate_type="PAYMENT_REQUEST",
        aggregate_id=str(pr.id),
        event_type="PAYMENT_REQUEST_CREATED",
        topic="nexora.events.notifications",
        partition_key=str(payer.id),
        payload={
            "payment_request_id": str(pr.id),
            "reference": pr.reference,
            "requester_user_id": str(auth.user.id),
            "requester_name": auth.user.full_name,
            "payer_user_id": str(payer.id),
            "amount_minor": pr.amount_minor,
            "amount_formatted": format_minor(pr.amount_minor, pr.currency),
            "currency": pr.currency,
            "description": pr.description,
        },
    )
    await db.commit()
    return _serialize_pr(pr, {auth.user.id: auth.user, payer.id: payer})


@router.post("/{request_id}/accept")
async def accept_payment_request(
    request_id: uuid.UUID,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    res = await db.execute(
        select(PaymentRequest).where(PaymentRequest.id == request_id).with_for_update()
    )
    pr = res.scalar_one_or_none()
    if pr is None:
        raise NotFoundError("PAYMENT_REQUEST_NOT_FOUND", "Payment request not found.")
    if pr.payer_user_id != auth.user.id:
        raise AuthorizationError("FORBIDDEN", "Only the designated payer can accept this request.")
    if pr.status != PaymentRequestStatus.PENDING.value:
        raise ConflictError("INVALID_REQUEST_STATE", f"Payment request is already '{pr.status}'.")
    if pr.expires_at <= datetime.now(UTC):
        pr.status = PaymentRequestStatus.EXPIRED.value
        await db.commit()
        raise ConflictError("PAYMENT_REQUEST_EXPIRED", "Payment request has expired.")

    payer = await db.get(User, auth.user.id)
    assert payer is not None
    key = idempotency_key or f"payreq-accept-{pr.id}"
    _, transfer_payload = await execute_p2p_transfer(
        db,
        sender_user=payer,
        idempotency_key=key,
        amount_minor=pr.amount_minor,
        currency=pr.currency,
        recipient_id=pr.requester_user_id,
        description=pr.description or f"Fulfilled request {pr.reference}",
        step_up_verified=auth.step_up_verified,
        operation_name="PAYMENT_REQUEST_ACCEPT",
    )
    pr.status = PaymentRequestStatus.ACCEPTED.value
    pr.linked_transaction_id = uuid.UUID(transfer_payload["transaction_id"])
    pr.updated_at = datetime.now(UTC)
    await db.commit()
    return {"payment_request_id": str(pr.id), "status": pr.status, "transfer": transfer_payload}


@router.post("/{request_id}/decline")
async def decline_payment_request(
    request_id: uuid.UUID,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    pr = await db.get(PaymentRequest, request_id)
    if pr is None:
        raise NotFoundError("PAYMENT_REQUEST_NOT_FOUND", "Payment request not found.")
    if pr.payer_user_id != auth.user.id:
        raise AuthorizationError("FORBIDDEN", "Only the payer can decline this request.")
    if pr.status != PaymentRequestStatus.PENDING.value:
        raise ConflictError("INVALID_REQUEST_STATE", f"Cannot decline request in status '{pr.status}'.")
    pr.status = PaymentRequestStatus.DECLINED.value
    pr.updated_at = datetime.now(UTC)
    await db.commit()
    return {"payment_request_id": str(pr.id), "status": pr.status}


@router.post("/{request_id}/cancel")
async def cancel_payment_request(
    request_id: uuid.UUID,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    pr = await db.get(PaymentRequest, request_id)
    if pr is None:
        raise NotFoundError("PAYMENT_REQUEST_NOT_FOUND", "Payment request not found.")
    if pr.requester_user_id != auth.user.id:
        raise AuthorizationError("FORBIDDEN", "Only the requester can cancel this request.")
    if pr.status != PaymentRequestStatus.PENDING.value:
        raise ConflictError("INVALID_REQUEST_STATE", f"Cannot cancel request in status '{pr.status}'.")
    pr.status = PaymentRequestStatus.CANCELLED.value
    pr.updated_at = datetime.now(UTC)
    await db.commit()
    return {"payment_request_id": str(pr.id), "status": pr.status}
