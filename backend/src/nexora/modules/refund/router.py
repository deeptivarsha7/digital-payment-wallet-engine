import uuid

from fastapi import APIRouter, Depends, Header
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import false, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.database import get_db, get_session_factory, run_with_deadlock_retry
from nexora.core.enums import ADMIN_ROLES
from nexora.core.exceptions import AuthorizationError, NotFoundError
from nexora.core.money import (
    StrictMoneyMinor,
    format_minor,
    resolve_minor_from_input,
    validate_positive_minor,
)
from nexora.modules.auth.dependencies import AuthContext, get_current_auth
from nexora.modules.ledger.models import LedgerTransaction
from nexora.modules.refund.models import Refund
from nexora.modules.refund.service import execute_refund
from nexora.modules.user.models import User
from nexora.modules.wallet.models import Wallet

router = APIRouter(prefix="/refunds", tags=["Refunds"])


class CreateRefundRequest(BaseModel):
    original_transaction_id: uuid.UUID
    amount_minor: StrictMoneyMinor | None = None
    amount: str | None = Field(default=None, min_length=1, max_length=32)
    reason: str = Field(min_length=3, max_length=255)


@router.get("")
async def list_refunds(
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    if auth.role in ADMIN_ROLES:
        res = await db.execute(select(Refund).order_by(Refund.created_at.desc()).limit(100))
    else:
        w_res = await db.execute(select(Wallet.id).where(Wallet.user_id == auth.user.id))
        w_ids = list(w_res.scalars().all())
        tx_res = await db.execute(
            select(LedgerTransaction.id).where(
                or_(
                    LedgerTransaction.source_wallet_id.in_(w_ids),
                    LedgerTransaction.destination_wallet_id.in_(w_ids),
                )
            )
        )
        tx_ids = list(tx_res.scalars().all())
        res = await db.execute(
            select(Refund)
            .where(
                or_(
                    Refund.initiated_by_user_id == auth.user.id,
                    Refund.original_transaction_id.in_(tx_ids) if tx_ids else false(),
                )
            )
            .order_by(Refund.created_at.desc())
            .limit(100)
        )
    return {
        "items": [
            {
                "id": str(r.id),
                "reference": r.reference,
                "original_transaction_id": str(r.original_transaction_id),
                "refund_transaction_id": str(r.refund_transaction_id) if r.refund_transaction_id else None,
                "amount_minor": r.amount_minor,
                "amount_formatted": format_minor(r.amount_minor, r.currency),
                "currency": r.currency,
                "reason": r.reason,
                "status": r.status,
                "created_at": r.created_at.isoformat(),
            }
            for r in res.scalars().all()
        ]
    }


@router.post("", status_code=201)
async def create_refund(
    body: CreateRefundRequest,
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
    auth: AuthContext = Depends(get_current_auth),
):
    factory = get_session_factory()

    async def _run() -> tuple[int, dict]:
        async with factory() as session:
            try:
                actor = await session.get(User, auth.user.id)
                if actor is None:
                    raise AuthorizationError("USER_NOT_FOUND", "Authenticated user not found.")
                if body.amount is not None:
                    orig = await session.get(LedgerTransaction, body.original_transaction_id)
                    if orig is None:
                        raise NotFoundError("TRANSACTION_NOT_FOUND", "Original transaction not found.")
                    resolved_minor = resolve_minor_from_input(body.amount_minor, body.amount, orig.currency)
                elif body.amount_minor is not None:
                    resolved_minor = validate_positive_minor(body.amount_minor)
                else:
                    resolved_minor = resolve_minor_from_input(None, None, "INR")
                code, payload = await execute_refund(
                    session,
                    actor=actor,
                    idempotency_key=idempotency_key,
                    original_transaction_id=body.original_transaction_id,
                    amount_minor=resolved_minor,
                    reason=body.reason,
                )
                await session.commit()
                return code, payload
            except Exception:
                await session.rollback()
                raise

    status_code, payload = await run_with_deadlock_retry(_run)
    return JSONResponse(status_code=status_code, content=payload)
