import calendar
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.database import get_db, get_session_factory
from nexora.core.enums import RecurringFrequency, RecurringStatus
from nexora.core.exceptions import AuthorizationError, NexoraError, NotFoundError, ValidationError
from nexora.core.money import (
    StrictMoneyMinor,
    format_minor,
    resolve_minor_from_input,
    validate_currency,
)
from nexora.modules.auth.dependencies import AuthContext, get_current_auth
from nexora.modules.notification.models import Notification
from nexora.modules.recurring.models import RecurringPayment
from nexora.modules.transfer.service import execute_p2p_transfer
from nexora.modules.user.models import User
from nexora.modules.user.resolver import resolve_user_by_identifier
from nexora.modules.wallet.service import get_default_wallet_for_user, get_owned_wallet

router = APIRouter(prefix="/recurring-payments", tags=["Recurring Payments"])


class CreateRecurringRequest(BaseModel):
    recipient_email: EmailStr | None = None
    recipient_identifier: str | None = Field(default=None, min_length=2, max_length=255)
    source_wallet_id: uuid.UUID | None = None
    amount_minor: StrictMoneyMinor | None = None
    amount: str | None = Field(default=None, min_length=1, max_length=32)
    currency: str = Field(default="INR", min_length=3, max_length=3)
    frequency: RecurringFrequency
    description: str | None = Field(default=None, max_length=255)
    max_executions: int | None = Field(default=None, ge=1, le=365)
    start_immediately: bool = False


def _advance_next_run(current: datetime, frequency: str) -> datetime:
    if frequency == RecurringFrequency.DAILY.value:
        return current + timedelta(days=1)
    if frequency == RecurringFrequency.WEEKLY.value:
        return current + timedelta(weeks=1)
    year = current.year + (1 if current.month == 12 else 0)
    month = 1 if current.month == 12 else current.month + 1
    max_day = calendar.monthrange(year, month)[1]
    return current.replace(year=year, month=month, day=min(current.day, max_day))


async def process_due_recurring_payments(user_id: uuid.UUID | None = None) -> int:
    """Execute due recurring transfers using period-scoped idempotency keys and per-schedule savepoints."""
    factory = get_session_factory()
    now = datetime.now(UTC)
    processed = 0

    async with factory() as session:
        stmt = select(RecurringPayment).where(
            RecurringPayment.status == RecurringStatus.ACTIVE.value,
            RecurringPayment.next_run_at <= now,
        )
        if user_id is not None:
            stmt = stmt.where(RecurringPayment.user_id == user_id)

        res = await session.execute(
            stmt.order_by(RecurringPayment.next_run_at.asc())
            .limit(20)
            .with_for_update(skip_locked=True)
        )
        due_items = res.scalars().all()
        for rp in due_items:
            sender = await session.get(User, rp.user_id)
            if sender is None:
                continue
            cycle_key = f"recurring:{rp.id}:cycle:{rp.execution_count + 1}"
            try:
                async with session.begin_nested():
                    await execute_p2p_transfer(
                        session,
                        sender_user=sender,
                        idempotency_key=cycle_key,
                        amount_minor=rp.amount_minor,
                        currency=rp.currency,
                        recipient_id=rp.recipient_user_id,
                        source_wallet_id=rp.source_wallet_id,
                        description=rp.description or f"Recurring ({rp.frequency}) payment",
                        operation_name="RECURRING_PAYMENT",
                        bypass_risk_velocity=True,
                    )
                rp.execution_count += 1
                rp.consecutive_failures = 0
                rp.last_run_at = now
                rp.last_error = None
                if rp.max_executions is not None and rp.execution_count >= rp.max_executions:
                    rp.status = RecurringStatus.COMPLETED.value
                else:
                    next_dt = _advance_next_run(rp.next_run_at, rp.frequency)
                    while next_dt <= now:
                        next_dt = _advance_next_run(next_dt, rp.frequency)
                    rp.next_run_at = next_dt
                processed += 1
            except Exception as exc:
                rp.consecutive_failures += 1
                rp.last_error = (
                    f"{exc.code}: {exc.message}"[:240]
                    if isinstance(exc, NexoraError)
                    else exc.__class__.__name__
                )
                if rp.consecutive_failures >= 3:
                    rp.status = RecurringStatus.PAUSED.value
                    session.add(
                        Notification(
                            user_id=rp.user_id,
                            title="Autopay Schedule Paused",
                            message=(
                                f"Recurring payment ({format_minor(rp.amount_minor, rp.currency)} {rp.frequency}) "
                                f"was paused after 3 failed attempts: {rp.last_error}"
                            ),
                            category="RECURRING",
                            severity="ALERT",
                        )
                    )
                else:
                    rp.next_run_at = now + timedelta(minutes=15)
                    session.add(
                        Notification(
                            user_id=rp.user_id,
                            title="Autopay Payment Retrying",
                            message=(
                                f"Scheduled payment of {format_minor(rp.amount_minor, rp.currency)} failed "
                                f"(attempt {rp.consecutive_failures}/3): {rp.last_error}"
                            ),
                            category="RECURRING",
                            severity="WARNING",
                        )
                    )
        await session.commit()
    return processed


@router.get("")
async def list_recurring(
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    res = await db.execute(
        select(RecurringPayment)
        .where(RecurringPayment.user_id == auth.user.id)
        .order_by(RecurringPayment.created_at.desc())
    )
    items = res.scalars().all()
    rec_ids = {r.recipient_user_id for r in items}
    users_map: dict[uuid.UUID, User] = {}
    if rec_ids:
        u_res = await db.execute(select(User).where(User.id.in_(rec_ids)))
        users_map = {u.id: u for u in u_res.scalars().all()}
    return {
        "items": [
            {
                "id": str(r.id),
                "recipient_user_id": str(r.recipient_user_id),
                "recipient_name": users_map[r.recipient_user_id].full_name if r.recipient_user_id in users_map else None,
                "recipient_email": users_map[r.recipient_user_id].email if r.recipient_user_id in users_map else None,
                "amount_minor": r.amount_minor,
                "amount_formatted": format_minor(r.amount_minor, r.currency),
                "currency": r.currency,
                "frequency": r.frequency,
                "description": r.description,
                "status": r.status,
                "execution_count": r.execution_count,
                "max_executions": r.max_executions,
                "consecutive_failures": r.consecutive_failures,
                "next_run_at": r.next_run_at.isoformat(),
                "last_run_at": r.last_run_at.isoformat() if r.last_run_at else None,
                "last_error": r.last_error,
            }
            for r in items
        ]
    }


@router.post("", status_code=201)
async def create_recurring(
    body: CreateRecurringRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    spec = validate_currency(body.currency)
    resolved_amount_minor = resolve_minor_from_input(body.amount_minor, body.amount, spec.code)

    if not body.recipient_email and not body.recipient_identifier:
        raise ValidationError("RECIPIENT_REQUIRED", "Specify recipient_email or recipient_identifier.")

    recipient = await resolve_user_by_identifier(
        db,
        email=body.recipient_email,
        identifier=body.recipient_identifier,
    )
    if recipient is None:
        raise NotFoundError("RECIPIENT_NOT_FOUND", "Recipient user not found.")
    if recipient.id == auth.user.id:
        raise ValidationError("SELF_RECURRING_INVALID", "Cannot schedule recurring payment to yourself.")

    if body.source_wallet_id is not None:
        wallet = await get_owned_wallet(db, wallet_id=body.source_wallet_id, user_id=auth.user.id)
        if wallet.currency != spec.code:
            raise ValidationError("CURRENCY_MISMATCH", f"Selected wallet is {wallet.currency}, not {spec.code}.")
    else:
        wallet = await get_default_wallet_for_user(db, user_id=auth.user.id, currency=spec.code)
    now = datetime.now(UTC)
    next_run = now if body.start_immediately else _advance_next_run(now, body.frequency.value)

    rp = RecurringPayment(
        user_id=auth.user.id,
        source_wallet_id=wallet.id,
        recipient_user_id=recipient.id,
        amount_minor=resolved_amount_minor,
        currency=spec.code,
        frequency=body.frequency.value,
        description=body.description or f"Scheduled transfer to {recipient.full_name}",
        status=RecurringStatus.ACTIVE.value,
        next_run_at=next_run,
        max_executions=body.max_executions,
    )
    db.add(rp)
    await db.commit()

    if body.start_immediately:
        await process_due_recurring_payments(user_id=auth.user.id)
        await db.refresh(rp)

    return {
        "id": str(rp.id),
        "recipient_email": recipient.email,
        "amount_minor": rp.amount_minor,
        "amount_formatted": format_minor(rp.amount_minor, rp.currency),
        "currency": rp.currency,
        "frequency": rp.frequency,
        "status": rp.status,
        "execution_count": rp.execution_count,
        "next_run_at": rp.next_run_at.isoformat(),
    }


@router.post("/{recurring_id}/{action}")
async def update_recurring_status(
    recurring_id: uuid.UUID,
    action: str,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    rp = await db.get(RecurringPayment, recurring_id)
    if rp is None:
        raise NotFoundError("RECURRING_NOT_FOUND", "Recurring schedule not found.")
    if rp.user_id != auth.user.id:
        raise AuthorizationError("FORBIDDEN", "Not authorized to modify this recurring payment.")
    action_map = {
        "pause": RecurringStatus.PAUSED.value,
        "resume": RecurringStatus.ACTIVE.value,
        "cancel": RecurringStatus.CANCELLED.value,
    }
    if action not in action_map:
        raise ValidationError("INVALID_ACTION", "Action must be pause, resume, or cancel.")
    rp.status = action_map[action]
    if action == "resume":
        rp.consecutive_failures = 0
        rp.last_error = None
    rp.updated_at = datetime.now(UTC)
    await db.commit()
    return {"id": str(rp.id), "status": rp.status}


@router.post("/execute-due-now")
async def trigger_due_recurring_now(auth: AuthContext = Depends(get_current_auth)):
    count = await process_due_recurring_payments(user_id=auth.user.id)
    return {"executed_count": count}
