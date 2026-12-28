import uuid

from fastapi import APIRouter, Depends, Header
from fastapi.responses import JSONResponse
from pydantic import BaseModel, EmailStr, Field

from nexora.core.database import get_session_factory, run_with_deadlock_retry
from nexora.core.enums import SpendingCategory
from nexora.core.exceptions import AuthenticationError
from nexora.core.money import StrictMoneyMinor, resolve_minor_from_input
from nexora.core.rate_limit import rate_limiter
from nexora.modules.auth.dependencies import AuthContext
from nexora.modules.auth.pin_service import require_payment_pin_if_enabled
from nexora.modules.transfer.service import execute_p2p_transfer
from nexora.modules.user.models import User

router = APIRouter(prefix="/transfers", tags=["Transfers"])


class TransferRequest(BaseModel):
    recipient_id: uuid.UUID | None = None
    recipient_email: EmailStr | None = None
    recipient_identifier: str | None = Field(default=None, min_length=2, max_length=255)
    source_wallet_id: uuid.UUID | None = None
    amount_minor: StrictMoneyMinor | None = None
    amount: str | None = Field(default=None, min_length=1, max_length=32)
    currency: str = Field(default="INR", min_length=3, max_length=3)
    description: str | None = Field(default=None, max_length=255)
    category: str = Field(default=SpendingCategory.TRANSFERS.value, max_length=32)


@router.post("", status_code=201)
async def create_transfer(
    body: TransferRequest,
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
    auth: AuthContext = Depends(require_payment_pin_if_enabled),
):
    await rate_limiter.check_and_increment(f"transfer:user:{auth.user.id}", limit=120, window_seconds=60)
    resolved_amount_minor = resolve_minor_from_input(body.amount_minor, body.amount, body.currency)
    factory = get_session_factory()

    async def _run() -> tuple[int, dict]:
        async with factory() as session:
            try:
                sender = await session.get(User, auth.user.id)
                if sender is None:
                    raise AuthenticationError("USER_NOT_FOUND", "Sender account not found.")
                status_code, payload = await execute_p2p_transfer(
                    session,
                    sender_user=sender,
                    idempotency_key=idempotency_key,
                    amount_minor=resolved_amount_minor,
                    currency=body.currency,
                    recipient_id=body.recipient_id,
                    recipient_email=body.recipient_email,
                    recipient_identifier=body.recipient_identifier,
                    source_wallet_id=body.source_wallet_id,
                    description=body.description,
                    category=body.category,
                    step_up_verified=auth.step_up_verified,
                )
                await session.commit()
                return status_code, payload
            except Exception:
                await session.rollback()
                raise

    status_code, payload = await run_with_deadlock_retry(_run)
    return JSONResponse(status_code=status_code, content=payload)
