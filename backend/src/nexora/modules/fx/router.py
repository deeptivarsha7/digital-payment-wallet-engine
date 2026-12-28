import uuid

from fastapi import APIRouter, Depends, Header, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.database import get_db, get_session_factory, run_with_deadlock_retry
from nexora.core.exceptions import AuthorizationError
from nexora.core.money import (
    StrictMoneyMinor,
    format_minor,
    resolve_minor_from_input,
    validate_currency,
    validate_positive_minor,
)
from nexora.modules.auth.dependencies import AuthContext, get_current_auth
from nexora.modules.auth.pin_service import require_payment_pin_if_enabled
from nexora.modules.fx.models import FxConversion
from nexora.modules.fx.rates import DEFAULT_FX_FEE_BPS, get_rate_board
from nexora.modules.fx.service import create_fx_quote, execute_fx_conversion
from nexora.modules.user.models import User
from nexora.modules.wallet.service import get_owned_wallet

router = APIRouter(prefix="/fx", tags=["Multi-Currency FX Exchange"])


class FxQuoteRequest(BaseModel):
    source_currency: str = Field(min_length=3, max_length=3)
    target_currency: str = Field(min_length=3, max_length=3)
    gross_source_minor: StrictMoneyMinor | None = None
    gross_source_amount: str | None = Field(default=None, min_length=1, max_length=32)


class FxConvertRequest(BaseModel):
    source_wallet_id: uuid.UUID
    destination_wallet_id: uuid.UUID
    gross_source_minor: StrictMoneyMinor | None = None
    gross_source_amount: str | None = Field(default=None, min_length=1, max_length=32)
    quote_id: uuid.UUID | None = None


@router.get("/rates")
async def list_fx_rates(base: str = Query(default="INR", min_length=3, max_length=3)):
    spec = validate_currency(base)
    return {
        "base_currency": spec.code,
        "fee_bps": DEFAULT_FX_FEE_BPS,
        "rates": get_rate_board(spec.code),
    }


@router.post("/quote", status_code=201)
async def generate_fx_quote(
    body: FxQuoteRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    resolved_gross = resolve_minor_from_input(
        body.gross_source_minor, body.gross_source_amount, body.source_currency
    )
    payload = await create_fx_quote(
        db,
        user_id=auth.user.id,
        source_currency=body.source_currency,
        target_currency=body.target_currency,
        gross_source_minor=resolved_gross,
    )
    await db.commit()
    return payload


@router.post("/convert", status_code=201)
async def convert_currency(
    body: FxConvertRequest,
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
    auth: AuthContext = Depends(require_payment_pin_if_enabled),
):
    factory = get_session_factory()

    async def _run() -> tuple[int, dict]:
        async with factory() as session:
            try:
                user = await session.get(User, auth.user.id)
                if user is None:
                    raise AuthorizationError("USER_NOT_FOUND", "Authenticated user not found.")
                if body.gross_source_amount is not None:
                    src_wallet = await get_owned_wallet(
                        session, wallet_id=body.source_wallet_id, user_id=auth.user.id
                    )
                    resolved_gross = resolve_minor_from_input(
                        body.gross_source_minor, body.gross_source_amount, src_wallet.currency
                    )
                elif body.gross_source_minor is not None:
                    resolved_gross = validate_positive_minor(body.gross_source_minor)
                else:
                    resolved_gross = resolve_minor_from_input(None, None, "INR")
                status_code, payload = await execute_fx_conversion(
                    session,
                    user=user,
                    idempotency_key=idempotency_key,
                    source_wallet_id=body.source_wallet_id,
                    destination_wallet_id=body.destination_wallet_id,
                    gross_source_minor=resolved_gross,
                    quote_id=body.quote_id,
                    step_up_verified=auth.step_up_verified,
                )
                await session.commit()
                return status_code, payload
            except Exception:
                await session.rollback()
                raise

    status_code, payload = await run_with_deadlock_retry(_run)
    return JSONResponse(status_code=status_code, content=payload)


@router.get("/conversions")
async def list_my_fx_conversions(
    limit: int = Query(default=25, ge=1, le=100),
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    res = await db.execute(
        select(FxConversion)
        .where(FxConversion.user_id == auth.user.id)
        .order_by(FxConversion.created_at.desc())
        .limit(limit)
    )
    return {
        "items": [
            {
                "id": str(c.id),
                "conversion_reference": c.conversion_reference,
                "source_currency": c.source_currency,
                "target_currency": c.target_currency,
                "gross_source_minor": c.gross_source_minor,
                "gross_source_formatted": format_minor(c.gross_source_minor, c.source_currency),
                "fee_minor": c.fee_minor,
                "fee_formatted": format_minor(c.fee_minor, c.source_currency),
                "target_amount_minor": c.target_amount_minor,
                "target_amount_formatted": format_minor(c.target_amount_minor, c.target_currency),
                "exchange_rate": c.exchange_rate_str,
                "sell_transaction_id": str(c.sell_transaction_id),
                "buy_transaction_id": str(c.buy_transaction_id),
                "created_at": c.created_at.isoformat(),
            }
            for c in res.scalars().all()
        ]
    }
