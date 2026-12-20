import asyncio
import secrets
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Header
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from nexora.core.database import get_session_factory, run_with_deadlock_retry
from nexora.core.enums import (
    EntryType,
    HoldStatus,
    PaymentMethodType,
    ProviderSimMode,
    SpendingCategory,
    TransactionStatus,
    TransactionType,
)
from nexora.core.exceptions import NotFoundError
from nexora.core.money import format_minor, validate_currency, validate_positive_minor
from nexora.modules.auth.dependencies import AuthContext, get_current_auth
from nexora.modules.funding.models import PaymentMethod
from nexora.modules.idempotency.service import acquire_idempotency, complete_idempotency
from nexora.modules.ledger.service import (
    LedgerLeg,
    get_wallet_accounts,
    post_double_entry_transaction,
)
from nexora.modules.provider_sim.service import (
    build_signed_webhook,
    generate_provider_ref,
    process_verified_provider_webhook,
    register_provider_operation,
)
from nexora.modules.risk.service import evaluate_outgoing_risk
from nexora.modules.wallet.models import TransactionHold
from nexora.modules.wallet.service import get_default_wallet_for_user, get_owned_wallet

router = APIRouter(prefix="/withdrawals", tags=["Withdrawals"])


class WithdrawalRequest(BaseModel):
    wallet_id: uuid.UUID | None = None
    payment_method_id: uuid.UUID | None = None
    amount_minor: int = Field(gt=0)
    currency: str = Field(default="INR", min_length=3, max_length=3)
    sim_mode: ProviderSimMode = ProviderSimMode.SUCCESS
    description: str | None = Field(default=None, max_length=255)


async def _delayed_withdrawal_webhook(
    *,
    provider_reference: str,
    amount_minor: int,
    currency: str,
) -> None:
    await asyncio.sleep(1.5)
    raw_body, headers = build_signed_webhook(
        provider_event_id=f"evt-{secrets.token_hex(8)}",
        provider_reference=provider_reference,
        event_type="WITHDRAWAL_SUCCEEDED",
        operation_type="WITHDRAWAL",
        amount_minor=amount_minor,
        currency=currency,
        status="SUCCEEDED",
    )
    factory = get_session_factory()
    async with factory() as session:
        await process_verified_provider_webhook(
            session,
            raw_body=raw_body,
            timestamp_header=headers["X-Nexora-Timestamp"],
            signature_header=headers["X-Nexora-Signature"],
        )
        await session.commit()


@router.post("", status_code=201)
async def initiate_withdrawal(
    body: WithdrawalRequest,
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
    auth: AuthContext = Depends(get_current_auth),
):
    spec = validate_currency(body.currency)
    validate_positive_minor(body.amount_minor)
    factory = get_session_factory()

    async def _run() -> tuple[int, dict, bool]:
        async with factory() as session:
            try:
                idem = await acquire_idempotency(
                    session,
                    user_id=auth.user.id,
                    operation="WITHDRAWAL",
                    idempotency_key=idempotency_key,
                    payload=body.model_dump(mode="json"),
                )
                if not idem.is_new and idem.replay_body is not None:
                    await session.commit()
                    return (
                        idem.replay_status_code or 200,
                        {**idem.replay_body, "idempotent_replay": True},
                        False,
                    )

                if body.wallet_id:
                    wallet = await get_owned_wallet(session, wallet_id=body.wallet_id, user_id=auth.user.id)
                else:
                    wallet = await get_default_wallet_for_user(session, user_id=auth.user.id, currency=spec.code)

                bank_label = "Simulated Linked Bank Account"
                if body.payment_method_id:
                    pm = await session.get(PaymentMethod, body.payment_method_id)
                    if pm is None or pm.user_id != auth.user.id:
                        raise NotFoundError("PAYMENT_METHOD_NOT_FOUND", "Bank account not found.")
                    bank_label = f"{pm.label} ({pm.masked_identifier})"
                else:
                    pm_res = await session.execute(
                        select(PaymentMethod).where(
                            PaymentMethod.user_id == auth.user.id,
                            PaymentMethod.method_type == PaymentMethodType.BANK_ACCOUNT.value,
                        )
                    )
                    pm = pm_res.scalars().first()
                    if pm is not None:
                        bank_label = f"{pm.label} ({pm.masked_identifier})"

                risk_res = await evaluate_outgoing_risk(
                    session,
                    user_id=auth.user.id,
                    wallet=wallet,
                    operation="WITHDRAWAL",
                    amount_minor=body.amount_minor,
                    currency=spec.code,
                    step_up_verified=auth.step_up_verified,
                    enforce=True,
                )

                src_avail, src_held = await get_wallet_accounts(session, wallet.id)
                provider_ref = generate_provider_ref("WDR")

                initial_status = (
                    TransactionStatus.UNKNOWN
                    if body.sim_mode in (ProviderSimMode.TIMEOUT, ProviderSimMode.UNAVAILABLE, ProviderSimMode.UNKNOWN)
                    else TransactionStatus.PENDING
                )

                # Step 1: Reserve funds atomically via hold (WALLET_AVAILABLE -> WALLET_HELD)
                tx = await post_double_entry_transaction(
                    session,
                    tx_type=TransactionType.WITHDRAWAL,
                    status=initial_status,
                    currency=spec.code,
                    amount_minor=body.amount_minor,
                    legs=[
                        LedgerLeg(
                            account_id=src_avail.id,
                            entry_type=EntryType.DEBIT,
                            amount_minor=body.amount_minor,
                            description=f"Reserve funds for withdrawal {provider_ref}",
                        ),
                        LedgerLeg(
                            account_id=src_held.id,
                            entry_type=EntryType.CREDIT,
                            amount_minor=body.amount_minor,
                            description=f"Held pending bank payout {provider_ref}",
                        ),
                    ],
                    initiator_user_id=auth.user.id,
                    source_wallet_id=wallet.id,
                    external_reference=provider_ref,
                    category=SpendingCategory.WITHDRAWAL.value,
                    description=body.description or f"Withdrawal to {bank_label}",
                    metadata={
                        "bank_label": bank_label,
                        "sim_mode": body.sim_mode.value,
                        "risk_assessment_id": str(risk_res.assessment.id),
                    },
                    actor_id=auth.user.id,
                    transition_reason="Funds placed on hold for simulated bank withdrawal",
                )
                risk_res.assessment.transaction_id = tx.id

                hold = TransactionHold(
                    wallet_id=wallet.id,
                    transaction_id=tx.id,
                    amount_minor=body.amount_minor,
                    currency=spec.code,
                    status=HoldStatus.ACTIVE.value,
                    reason=f"Pending withdrawal {provider_ref}",
                    expires_at=datetime.now(UTC) + timedelta(hours=24),
                )
                session.add(hold)
                await session.flush()

                await register_provider_operation(
                    session,
                    provider_reference=provider_ref,
                    operation_type="WITHDRAWAL",
                    internal_transaction_id=tx.id,
                    amount_minor=body.amount_minor,
                    currency=spec.code,
                    sim_mode=body.sim_mode,
                )

                if body.sim_mode in (
                    ProviderSimMode.SUCCESS,
                    ProviderSimMode.FAIL,
                    ProviderSimMode.DUPLICATE_WEBHOOK,
                ):
                    reported = "FAILED" if body.sim_mode == ProviderSimMode.FAIL else "SUCCEEDED"
                    raw_body, headers = build_signed_webhook(
                        provider_event_id=f"evt-{secrets.token_hex(8)}",
                        provider_reference=provider_ref,
                        event_type=f"WITHDRAWAL_{reported}",
                        operation_type="WITHDRAWAL",
                        amount_minor=body.amount_minor,
                        currency=spec.code,
                        status=reported,
                        failure_reason="SIMULATED_BANK_PAYOUT_FAILED" if reported == "FAILED" else None,
                    )
                    await process_verified_provider_webhook(
                        session,
                        raw_body=raw_body,
                        timestamp_header=headers["X-Nexora-Timestamp"],
                        signature_header=headers["X-Nexora-Signature"],
                    )
                    if body.sim_mode == ProviderSimMode.DUPLICATE_WEBHOOK:
                        await process_verified_provider_webhook(
                            session,
                            raw_body=raw_body,
                            timestamp_header=headers["X-Nexora-Timestamp"],
                            signature_header=headers["X-Nexora-Signature"],
                        )

                await session.refresh(tx)
                await session.refresh(hold)

                resp = {
                    "transaction_id": str(tx.id),
                    "reference": tx.reference,
                    "provider_reference": provider_ref,
                    "hold_id": str(hold.id),
                    "hold_status": hold.status,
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
                    session,
                    record_id=idem.record.id,
                    resource_id=tx.id,
                    status_code=201,
                    response_body=resp,
                )
                await session.commit()
                return 201, resp, body.sim_mode == ProviderSimMode.DELAYED
            except Exception:
                await session.rollback()
                raise

    status_code, payload, schedule_delayed = await run_with_deadlock_retry(_run)
    if schedule_delayed:
        asyncio.create_task(
            _delayed_withdrawal_webhook(
                provider_reference=payload["provider_reference"],
                amount_minor=payload["amount_minor"],
                currency=payload["currency"],
            )
        )
    return JSONResponse(status_code=status_code, content=payload)
