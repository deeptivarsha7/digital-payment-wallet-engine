import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from fastapi import APIRouter, Depends, Header
from fastapi.responses import JSONResponse
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import CursorResult, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.database import get_db
from nexora.core.enums import PaymentRequestStatus
from nexora.core.exceptions import AuthorizationError, ConflictError, NotFoundError, ValidationError
from nexora.core.money import (
    StrictMoneyMinor,
    format_minor,
    resolve_minor_from_input,
    validate_currency,
)
from nexora.core.rate_limit import rate_limiter
from nexora.modules.auth.dependencies import AuthContext, get_current_auth
from nexora.modules.auth.pin_service import require_payment_pin_if_enabled
from nexora.modules.idempotency.service import acquire_idempotency, complete_idempotency
from nexora.modules.ledger.service import append_outbox_event, generate_reference
from nexora.modules.notification.models import Notification
from nexora.modules.notification.router import ws_hub
from nexora.modules.payment_request.models import PaymentRequest
from nexora.modules.transfer.service import execute_p2p_transfer
from nexora.modules.user.models import User
from nexora.modules.user.resolver import resolve_user_by_identifier
from nexora.modules.wallet.service import ensure_user_wallet_for_currency

router = APIRouter(prefix="/payment-requests", tags=["Payment Requests"])


class CreatePaymentRequestBody(BaseModel):
    payer_id: uuid.UUID | None = None
    payer_email: EmailStr | None = None
    payer_identifier: str | None = Field(default=None, min_length=2, max_length=255)
    amount_minor: StrictMoneyMinor | None = None
    amount: str | None = Field(default=None, min_length=1, max_length=32)
    currency: str = Field(default="INR", min_length=3, max_length=3)
    description: str | None = Field(default=None, max_length=255)
    expires_in_hours: int = Field(default=72, ge=1, le=720)


class SplitParticipantInput(BaseModel):
    identifier: str = Field(min_length=2, max_length=255)
    amount_minor: StrictMoneyMinor | None = None
    amount: str | None = Field(default=None, min_length=1, max_length=32)


class CreateBillSplitBody(BaseModel):
    participants: list[SplitParticipantInput] = Field(min_length=1, max_length=12)
    total_amount_minor: StrictMoneyMinor | None = None
    total_amount: str | None = Field(default=None, min_length=1, max_length=32)
    currency: str = Field(default="INR", min_length=3, max_length=3)
    description: str = Field(default="Shared expense split", min_length=2, max_length=255)
    expires_in_hours: int = Field(default=72, ge=1, le=720)


def _serialize_pr(pr: PaymentRequest, users_map: dict[uuid.UUID, User]) -> dict:
    req_u = users_map.get(pr.requester_user_id)
    pay_u = users_map.get(pr.payer_user_id)
    return {
        "id": str(pr.id),
        "reference": pr.reference,
        "split_group_id": str(pr.split_group_id) if pr.split_group_id else None,
        "requester_user_id": str(pr.requester_user_id),
        "requester_name": req_u.full_name if req_u else None,
        "requester_email": req_u.email if req_u else None,
        "requester_handle": req_u.pay_handle if req_u else None,
        "payer_user_id": str(pr.payer_user_id),
        "payer_name": pay_u.full_name if pay_u else None,
        "payer_email": pay_u.email if pay_u else None,
        "payer_handle": pay_u.pay_handle if pay_u else None,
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
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    spec = validate_currency(body.currency)
    resolved_amount_minor = resolve_minor_from_input(body.amount_minor, body.amount, spec.code)

    if body.payer_id is None and body.payer_email is None and not body.payer_identifier:
        raise ValidationError("PAYER_REQUIRED", "Specify payer_id, payer_email, or payer_identifier.")

    idem = await acquire_idempotency(
        db,
        user_id=auth.user.id,
        operation="PAYMENT_REQUEST_CREATE",
        idempotency_key=idempotency_key,
        payload=body.model_dump(mode="json"),
    )
    if not idem.is_new and idem.replay_body is not None:
        return JSONResponse(
            status_code=idem.replay_status_code or 200,
            content={**idem.replay_body, "idempotent_replay": True},
        )

    payer = await resolve_user_by_identifier(
        db,
        user_id=body.payer_id,
        email=body.payer_email,
        identifier=body.payer_identifier,
    )

    if payer is None:
        raise NotFoundError("PAYER_NOT_FOUND", "Payer user not found.")
    if payer.id == auth.user.id:
        raise ValidationError("SELF_REQUEST_INVALID", "Cannot request money from yourself.")

    requester_wallet = await ensure_user_wallet_for_currency(db, user_id=auth.user.id, currency=spec.code)
    now = datetime.now(UTC)
    pr = PaymentRequest(
        reference=generate_reference("PRQ"),
        requester_user_id=auth.user.id,
        payer_user_id=payer.id,
        requester_wallet_id=requester_wallet.id,
        amount_minor=resolved_amount_minor,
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
    resp = _serialize_pr(pr, {auth.user.id: auth.user, payer.id: payer})
    await complete_idempotency(
        db,
        record_id=idem.record.id,
        resource_id=pr.id,
        status_code=201,
        response_body=resp,
    )
    await db.commit()
    return JSONResponse(status_code=201, content=resp)


@router.post("/split", status_code=201)
@router.post("/bill-splits", status_code=201)
async def create_bill_split(
    body: CreateBillSplitBody,
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    """Split a shared bill equally or by custom shares across multiple NexaPay friends."""
    spec = validate_currency(body.currency)
    idem = await acquire_idempotency(
        db,
        user_id=auth.user.id,
        operation="BILL_SPLIT_CREATE",
        idempotency_key=idempotency_key,
        payload=body.model_dump(mode="json"),
    )
    if not idem.is_new and idem.replay_body is not None:
        return JSONResponse(
            status_code=idem.replay_status_code or 200,
            content={**idem.replay_body, "idempotent_replay": True},
        )
    requester_wallet = await ensure_user_wallet_for_currency(db, user_id=auth.user.id, currency=spec.code)
    now = datetime.now(UTC)
    split_group_id = uuid.uuid4()

    custom_mode = all(p.amount_minor is not None or p.amount is not None for p in body.participants)
    shares: list[int]
    if custom_mode:
        shares = [
            resolve_minor_from_input(p.amount_minor, p.amount, spec.code)
            for p in body.participants
        ]
    else:
        if body.total_amount_minor is None and body.total_amount is None:
            raise ValidationError("AMOUNT_REQUIRED", "Provide total_amount_minor or per-participant amount_minor.")
        resolved_total = resolve_minor_from_input(body.total_amount_minor, body.total_amount, spec.code)
        n = len(body.participants)
        base, rem = divmod(resolved_total, n)
        if base <= 0:
            raise ValidationError("SPLIT_SHARE_TOO_SMALL", "Total amount is too small to split across participants.")
        shares = [base + (1 if idx < rem else 0) for idx in range(n)]

    seen_payers: set[uuid.UUID] = set()
    created_requests: list[PaymentRequest] = []
    users_map: dict[uuid.UUID, User] = {auth.user.id: auth.user}

    for part, share_minor in zip(body.participants, shares, strict=True):
        payer = await resolve_user_by_identifier(db, identifier=part.identifier)
        if payer is None or payer.status != "ACTIVE":
            raise NotFoundError("PAYER_NOT_FOUND", f"Participant '{part.identifier}' was not found.")
        if payer.id == auth.user.id:
            raise ValidationError("SELF_REQUEST_INVALID", "Exclude yourself from the payer list when splitting a bill.")
        if payer.id in seen_payers:
            raise ValidationError("DUPLICATE_SPLIT_PARTICIPANT", f"Duplicate participant '{part.identifier}' in split.")
        seen_payers.add(payer.id)
        users_map[payer.id] = payer

        pr = PaymentRequest(
            reference=generate_reference("PRQ"),
            split_group_id=split_group_id,
            requester_user_id=auth.user.id,
            payer_user_id=payer.id,
            requester_wallet_id=requester_wallet.id,
            amount_minor=share_minor,
            currency=spec.code,
            description=body.description.strip(),
            status=PaymentRequestStatus.PENDING.value,
            expires_at=now + timedelta(hours=body.expires_in_hours),
        )
        db.add(pr)
        await db.flush()
        created_requests.append(pr)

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

    split_resp = {
        "split_group_id": str(split_group_id),
        "currency": spec.code,
        "requests": [_serialize_pr(r, users_map) for r in created_requests],
    }
    await complete_idempotency(
        db,
        record_id=idem.record.id,
        resource_id=split_group_id,
        status_code=201,
        response_body=split_resp,
    )
    await db.commit()
    return JSONResponse(status_code=201, content=split_resp)


@router.post("/{request_id}/accept")
async def accept_payment_request(
    request_id: uuid.UUID,
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
    auth: AuthContext = Depends(require_payment_pin_if_enabled),
    db: AsyncSession = Depends(get_db),
):
    key = idempotency_key
    http_idem = await acquire_idempotency(
        db,
        user_id=auth.user.id,
        operation="PAYMENT_REQUEST_ACCEPT_HTTP",
        idempotency_key=key,
        payload={"request_id": str(request_id)},
    )
    if not http_idem.is_new and http_idem.replay_body is not None:
        await db.commit()
        return JSONResponse(
            status_code=http_idem.replay_status_code or 200,
            content={**http_idem.replay_body, "idempotent_replay": True},
        )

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
    if payer is None:
        raise AuthorizationError("USER_NOT_FOUND", "Authenticated user not found.")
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
    resp = {"payment_request_id": str(pr.id), "status": pr.status, "transfer": transfer_payload}
    await complete_idempotency(
        db,
        record_id=http_idem.record.id,
        resource_id=pr.id,
        status_code=200,
        response_body=resp,
    )
    await db.commit()
    return JSONResponse(status_code=200, content=resp)


@router.post("/{request_id}/decline")
async def decline_payment_request(
    request_id: uuid.UUID,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    idem = None
    if idempotency_key:
        idem = await acquire_idempotency(
            db,
            user_id=auth.user.id,
            operation="PAYMENT_REQUEST_DECLINE",
            idempotency_key=idempotency_key,
            payload={"request_id": str(request_id)},
        )
        if not idem.is_new and idem.replay_body is not None:
            await db.commit()
            return JSONResponse(
                status_code=idem.replay_status_code or 200,
                content={**idem.replay_body, "idempotent_replay": True},
            )
    pr = (
        await db.execute(select(PaymentRequest).where(PaymentRequest.id == request_id).with_for_update())
    ).scalar_one_or_none()
    if pr is None:
        raise NotFoundError("PAYMENT_REQUEST_NOT_FOUND", "Payment request not found.")
    if pr.payer_user_id != auth.user.id:
        raise AuthorizationError("FORBIDDEN", "Only the payer can decline this request.")
    now = datetime.now(UTC)
    upd = cast(
        CursorResult[Any],
        await db.execute(
            update(PaymentRequest)
            .where(PaymentRequest.id == request_id, PaymentRequest.status == PaymentRequestStatus.PENDING.value)
            .values(status=PaymentRequestStatus.DECLINED.value, updated_at=now)
        ),
    )
    if (upd.rowcount or 0) == 0:
        raise ConflictError("INVALID_REQUEST_STATE", f"Cannot decline request in status '{pr.status}'.")
    resp = {"payment_request_id": str(pr.id), "status": PaymentRequestStatus.DECLINED.value}
    if idem is not None:
        await complete_idempotency(
            db,
            record_id=idem.record.id,
            resource_id=pr.id,
            status_code=200,
            response_body=resp,
        )
    await db.commit()
    return JSONResponse(status_code=200, content=resp)


@router.post("/{request_id}/cancel")
async def cancel_payment_request(
    request_id: uuid.UUID,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    idem = None
    if idempotency_key:
        idem = await acquire_idempotency(
            db,
            user_id=auth.user.id,
            operation="PAYMENT_REQUEST_CANCEL",
            idempotency_key=idempotency_key,
            payload={"request_id": str(request_id)},
        )
        if not idem.is_new and idem.replay_body is not None:
            await db.commit()
            return JSONResponse(
                status_code=idem.replay_status_code or 200,
                content={**idem.replay_body, "idempotent_replay": True},
            )
    pr = (
        await db.execute(select(PaymentRequest).where(PaymentRequest.id == request_id).with_for_update())
    ).scalar_one_or_none()
    if pr is None:
        raise NotFoundError("PAYMENT_REQUEST_NOT_FOUND", "Payment request not found.")
    if pr.requester_user_id != auth.user.id:
        raise AuthorizationError("FORBIDDEN", "Only the requester can cancel this request.")
    now = datetime.now(UTC)
    upd = cast(
        CursorResult[Any],
        await db.execute(
            update(PaymentRequest)
            .where(PaymentRequest.id == request_id, PaymentRequest.status == PaymentRequestStatus.PENDING.value)
            .values(status=PaymentRequestStatus.CANCELLED.value, updated_at=now)
        ),
    )
    if (upd.rowcount or 0) == 0:
        raise ConflictError("INVALID_REQUEST_STATE", f"Cannot cancel request in status '{pr.status}'.")
    resp = {"payment_request_id": str(pr.id), "status": PaymentRequestStatus.CANCELLED.value}
    if idem is not None:
        await complete_idempotency(
            db,
            record_id=idem.record.id,
            resource_id=pr.id,
            status_code=200,
            response_body=resp,
        )
    await db.commit()
    return JSONResponse(status_code=200, content=resp)


@router.post("/{request_id}/remind")
async def send_payment_request_reminder(
    request_id: uuid.UUID,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    await rate_limiter.check_and_increment(f"pr:remind:{request_id}", limit=1, window_seconds=60)
    pr = await db.get(PaymentRequest, request_id)
    if pr is None:
        raise NotFoundError("PAYMENT_REQUEST_NOT_FOUND", "Payment request not found.")
    if pr.requester_user_id != auth.user.id:
        raise AuthorizationError("FORBIDDEN", "Only the requester can send a payment reminder.")
    if pr.status != PaymentRequestStatus.PENDING.value:
        raise ConflictError("INVALID_REQUEST_STATE", f"Cannot remind a '{pr.status}' request.")

    note = Notification(
        user_id=pr.payer_user_id,
        title="Payment Request Reminder",
        message=(
            f"{auth.user.full_name} reminded you about {format_minor(pr.amount_minor, pr.currency)} "
            f"({pr.reference}): {pr.description or 'Pending request'}."
        ),
        category="PAYMENT_REQUEST",
        severity="INFO",
    )
    db.add(note)
    await db.commit()
    await ws_hub.push_to_user(
        str(pr.payer_user_id),
        {
            "type": "NOTIFICATION",
            "id": str(note.id),
            "title": note.title,
            "message": note.message,
            "category": note.category,
            "severity": note.severity,
            "created_at": note.created_at.isoformat(),
        },
    )
    return {"status": "reminder_sent", "payment_request_id": str(pr.id)}
