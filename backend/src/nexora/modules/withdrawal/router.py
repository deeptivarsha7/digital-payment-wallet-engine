import secrets
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Header
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select, update

from nexora.core.config import get_settings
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
from nexora.core.exceptions import (
    AuthorizationError,
    ConflictError,
    LedgerInvariantError,
    NotFoundError,
    StateTransitionError,
    ValidationError,
)
from nexora.core.money import (
    StrictMoneyMinor,
    format_minor,
    resolve_minor_from_input,
    validate_currency,
)
from nexora.core.rate_limit import rate_limiter
from nexora.modules.audit.service import record_audit_log
from nexora.modules.auth.dependencies import AuthContext, get_current_auth
from nexora.modules.auth.pin_service import require_payment_pin_if_enabled
from nexora.modules.funding.models import PaymentMethod
from nexora.modules.idempotency.service import acquire_idempotency, complete_idempotency
from nexora.modules.ledger.models import LedgerTransaction
from nexora.modules.ledger.service import (
    LedgerLeg,
    OutboxEventSpec,
    get_wallet_accounts,
    post_double_entry_transaction,
)
from nexora.modules.provider_sim.jobs import enqueue_scheduled_job
from nexora.modules.provider_sim.models import ProviderTransaction, ScheduledJob
from nexora.modules.provider_sim.service import (
    build_signed_webhook,
    generate_provider_ref,
    get_provider_adapter,
    process_verified_provider_webhook,
)
from nexora.modules.risk.service import evaluate_outgoing_risk
from nexora.modules.wallet.models import TransactionHold
from nexora.modules.wallet.service import get_default_wallet_for_user, get_owned_wallet

router = APIRouter(prefix="/withdrawals", tags=["Withdrawals"])


class WithdrawalRequest(BaseModel):
    wallet_id: uuid.UUID | None = None
    payment_method_id: uuid.UUID | None = None
    amount_minor: StrictMoneyMinor | None = None
    amount: str | None = Field(default=None, min_length=1, max_length=32)
    currency: str = Field(default="INR", min_length=3, max_length=3)
    sim_mode: ProviderSimMode = ProviderSimMode.SUCCESS
    description: str | None = Field(default=None, max_length=255)


@router.post("", status_code=201)
async def initiate_withdrawal(
    body: WithdrawalRequest,
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
    auth: AuthContext = Depends(require_payment_pin_if_enabled),
):
    settings = get_settings()
    await rate_limiter.check_and_increment(f"withdrawal:user:{auth.user.id}", limit=150, window_seconds=60)
    spec = validate_currency(body.currency)
    resolved_amount_minor = resolve_minor_from_input(body.amount_minor, body.amount, spec.code)

    sim_enabled = settings.is_provider_simulator_enabled
    if not sim_enabled:
        if not settings.live_provider_configured:
            raise AuthorizationError(
                "LIVE_PROVIDER_NOT_CONFIGURED",
                "Live payout rail is not configured in this deployment; enable simulator in development or configure a certified payout adapter.",
            )
        if body.sim_mode != ProviderSimMode.SUCCESS:
            raise AuthorizationError(
                "PROVIDER_SIMULATOR_DISABLED",
                "Client-chosen simulation modes are disabled in production environments.",
            )
    if (settings.require_verified_contact_for_payouts or settings.is_non_dev) and not (
        auth.user.email_verified or auth.user.phone_verified
    ):
        raise AuthorizationError(
            "CONTACT_VERIFICATION_REQUIRED",
            "Verify your email or phone before initiating external bank payouts.",
        )
    factory = get_session_factory()

    async def _run() -> tuple[int, dict]:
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
                    )

                if body.wallet_id:
                    wallet = await get_owned_wallet(session, wallet_id=body.wallet_id, user_id=auth.user.id)
                    if wallet.currency != spec.code:
                        raise ValidationError(
                            "WALLET_CURRENCY_MISMATCH",
                            f"Source wallet currency {wallet.currency} does not match withdrawal currency {spec.code}.",
                        )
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
                        select(PaymentMethod)
                        .where(
                            PaymentMethod.user_id == auth.user.id,
                            PaymentMethod.method_type == PaymentMethodType.BANK_ACCOUNT.value,
                        )
                        .order_by(PaymentMethod.is_default.desc(), PaymentMethod.created_at.desc())
                    )
                    pm = pm_res.scalars().first()
                    if pm is not None:
                        bank_label = f"{pm.label} ({pm.masked_identifier})"
                if not sim_enabled and (
                    pm is None or not pm.is_verified or pm.provider_token.startswith("tok_sim_")
                ):
                    raise ValidationError(
                        "VERIFIED_BANK_REQUIRED",
                        "A verified live bank account (not a simulated method) is required for live payouts.",
                    )

                risk_res = await evaluate_outgoing_risk(
                    session,
                    user_id=auth.user.id,
                    wallet=wallet,
                    operation="WITHDRAWAL",
                    amount_minor=resolved_amount_minor,
                    currency=spec.code,
                    step_up_verified=auth.step_up_verified,
                    enforce=True,
                )

                src_avail, src_held = await get_wallet_accounts(session, wallet.id)
                provider_ref = generate_provider_ref("WDR")
                effective_mode = body.sim_mode if sim_enabled else ProviderSimMode.TIMEOUT
                initial_status = (
                    TransactionStatus.UNKNOWN
                    if sim_enabled and body.sim_mode in (ProviderSimMode.TIMEOUT, ProviderSimMode.UNAVAILABLE, ProviderSimMode.UNKNOWN)
                    else TransactionStatus.PENDING
                )

                # Step 1: Reserve funds atomically via hold (WALLET_AVAILABLE -> WALLET_HELD)
                tx = await post_double_entry_transaction(
                    session,
                    tx_type=TransactionType.WITHDRAWAL,
                    status=initial_status,
                    currency=spec.code,
                    amount_minor=resolved_amount_minor,
                    legs=[
                        LedgerLeg(
                            account_id=src_avail.id,
                            entry_type=EntryType.DEBIT,
                            amount_minor=resolved_amount_minor,
                            description=f"Reserve funds for withdrawal {provider_ref}",
                        ),
                        LedgerLeg(
                            account_id=src_held.id,
                            entry_type=EntryType.CREDIT,
                            amount_minor=resolved_amount_minor,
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
                    amount_minor=resolved_amount_minor,
                    currency=spec.code,
                    status=HoldStatus.ACTIVE.value,
                    reason=f"Pending withdrawal {provider_ref}",
                    expires_at=datetime.now(UTC) + timedelta(hours=24),
                )
                session.add(hold)
                await session.flush()

                provider_adapter = get_provider_adapter()
                await provider_adapter.register_operation(
                    session,
                    provider_reference=provider_ref,
                    operation_type="WITHDRAWAL",
                    internal_transaction_id=tx.id,
                    amount_minor=resolved_amount_minor,
                    currency=spec.code,
                    sim_mode=effective_mode,
                )

                if sim_enabled and body.sim_mode in (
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
                        amount_minor=resolved_amount_minor,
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
                    "sim_mode": body.sim_mode.value if sim_enabled else "WEBHOOK_ASYNC",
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
                if sim_enabled and body.sim_mode == ProviderSimMode.DELAYED:
                    enqueue_scheduled_job(
                        session,
                        job_type="DELAYED_WITHDRAWAL_WEBHOOK",
                        aggregate_id=provider_ref,
                        payload={
                            "provider_reference": provider_ref,
                            "amount_minor": resolved_amount_minor,
                            "currency": spec.code,
                            "status": "SUCCEEDED",
                            "event_type": "WITHDRAWAL_SUCCEEDED",
                            "operation_type": "WITHDRAWAL",
                        },
                        delay_seconds=1.5,
                    )
                await session.commit()
                return 201, resp
            except Exception:
                await session.rollback()
                raise

    status_code, payload = await run_with_deadlock_retry(_run)
    return JSONResponse(status_code=status_code, content=payload)


@router.post("/{withdrawal_id}/cancel")
async def cancel_pending_withdrawal(
    withdrawal_id: uuid.UUID,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    auth: AuthContext = Depends(get_current_auth),
):
    """Cancel an unsubmitted/pending withdrawal and atomically release held wallet balance back to available."""
    factory = get_session_factory()

    async def _run() -> tuple[int, dict]:
        async with factory() as session:
            try:
                idem_record_id: uuid.UUID | None = None
                if idempotency_key:
                    idem = await acquire_idempotency(
                        session,
                        user_id=auth.user.id,
                        operation="WITHDRAWAL_CANCEL",
                        idempotency_key=idempotency_key,
                        payload={"withdrawal_id": str(withdrawal_id)},
                    )
                    if not idem.is_new and idem.replay_body is not None:
                        return idem.replay_status_code or 200, {**idem.replay_body, "idempotent_replay": True}
                    idem_record_id = idem.record.id

                tx = (
                    await session.execute(
                        select(LedgerTransaction)
                        .where(
                            LedgerTransaction.id == withdrawal_id,
                            LedgerTransaction.tx_type == TransactionType.WITHDRAWAL.value,
                        )
                        .with_for_update()
                    )
                ).scalar_one_or_none()
                if tx is None:
                    raise NotFoundError("WITHDRAWAL_NOT_FOUND", "Withdrawal transaction not found.")
                if tx.initiator_user_id != auth.user.id:
                    raise AuthorizationError("FORBIDDEN", "Not authorized to cancel this withdrawal.")
                if tx.status == TransactionStatus.CANCELLED.value:
                    hold = (
                        await session.execute(
                            select(TransactionHold).where(TransactionHold.transaction_id == tx.id)
                        )
                    ).scalar_one_or_none()
                    resp = {
                        "transaction_id": str(tx.id),
                        "reference": tx.reference,
                        "status": tx.status,
                        "hold_id": str(hold.id) if hold else None,
                        "hold_status": hold.status if hold else HoldStatus.RELEASED.value,
                        "wallet_id": str(tx.source_wallet_id) if tx.source_wallet_id else None,
                        "currency": tx.currency,
                        "amount_minor": tx.amount_minor,
                        "amount_formatted": format_minor(tx.amount_minor, tx.currency),
                        "idempotent_replay": True,
                    }
                    if idem_record_id is not None:
                        await complete_idempotency(
                            session, record_id=idem_record_id, resource_id=tx.id, status_code=200, response_body=resp
                        )
                        await session.commit()
                    return 200, resp

                if tx.status == TransactionStatus.UNKNOWN.value:
                    raise ConflictError(
                        "WITHDRAWAL_CANCEL_FORBIDDEN_UNKNOWN",
                        "Cannot cancel a withdrawal while external bank status is UNKNOWN; run status sync or reconciliation first.",
                    )
                if tx.status not in (TransactionStatus.CREATED.value, TransactionStatus.PENDING.value):
                    raise StateTransitionError(tx.status, TransactionStatus.CANCELLED.value)
                if tx.source_wallet_id is None:
                    raise LedgerInvariantError("Withdrawal transaction missing source_wallet_id.")

                hold = (
                    await session.execute(
                        select(TransactionHold)
                        .where(TransactionHold.transaction_id == tx.id)
                        .with_for_update()
                    )
                ).scalar_one_or_none()
                if hold is None or hold.status != HoldStatus.ACTIVE.value:
                    raise ConflictError("WITHDRAWAL_HOLD_NOT_ACTIVE", "Withdrawal hold is no longer active.")

                src_avail, src_held = await get_wallet_accounts(session, tx.source_wallet_id)
                await post_double_entry_transaction(
                    session,
                    tx_type=TransactionType.WITHDRAWAL,
                    status=TransactionStatus.CANCELLED,
                    currency=tx.currency,
                    amount_minor=tx.amount_minor,
                    legs=[
                        LedgerLeg(
                            account_id=src_held.id,
                            entry_type=EntryType.DEBIT,
                            amount_minor=tx.amount_minor,
                            description=f"Release cancelled withdrawal hold {tx.external_reference or tx.reference}",
                        ),
                        LedgerLeg(
                            account_id=src_avail.id,
                            entry_type=EntryType.CREDIT,
                            amount_minor=tx.amount_minor,
                            description=f"Funds restored on customer cancellation {tx.external_reference or tx.reference}",
                        ),
                    ],
                    initiator_user_id=tx.initiator_user_id,
                    source_wallet_id=tx.source_wallet_id,
                    existing_transaction=tx,
                    actor_id=auth.user.id,
                    transition_reason="Customer cancelled pending withdrawal; hold released",
                    outbox_spec=OutboxEventSpec(
                        aggregate_type="WITHDRAWAL",
                        event_type="WITHDRAWAL_FAILED",
                        topic="nexora.events.withdrawals",
                        partition_key=str(tx.source_wallet_id),
                        payload={
                            "user_id": str(tx.initiator_user_id),
                            "wallet_id": str(tx.source_wallet_id),
                            "reference": tx.reference,
                            "amount_formatted": format_minor(tx.amount_minor, tx.currency),
                            "reason": "Cancelled by customer prior to bank settlement",
                        },
                    ),
                )
                hold.status = HoldStatus.RELEASED.value
                hold.updated_at = datetime.now(UTC)

                if tx.external_reference:
                    ptx = (
                        await session.execute(
                            select(ProviderTransaction)
                            .where(ProviderTransaction.provider_reference == tx.external_reference)
                            .with_for_update()
                        )
                    ).scalar_one_or_none()
                    if ptx is not None and ptx.status == "PENDING":
                        ptx.status = "FAILED"
                        ptx.failure_reason = "CUSTOMER_CANCELLED"
                    await session.execute(
                        update(ScheduledJob)
                        .where(
                            ScheduledJob.aggregate_id == tx.external_reference,
                            ScheduledJob.status == "PENDING",
                        )
                        .values(
                            status="FAILED",
                            last_error="CUSTOMER_CANCELLED",
                            completed_at=datetime.now(UTC),
                        )
                    )

                await record_audit_log(
                    session,
                    actor_user_id=auth.user.id,
                    actor_role=auth.user.role,
                    action="WITHDRAWAL_CANCELLED",
                    target_type="WITHDRAWAL",
                    target_id=str(tx.id),
                    reason="Customer cancelled pending withdrawal",
                    new_state={"reference": tx.reference, "hold_status": hold.status},
                    ip_address=auth.ip_address,
                )

                resp = {
                    "transaction_id": str(tx.id),
                    "reference": tx.reference,
                    "status": tx.status,
                    "hold_id": str(hold.id),
                    "hold_status": hold.status,
                    "wallet_id": str(tx.source_wallet_id),
                    "currency": tx.currency,
                    "amount_minor": tx.amount_minor,
                    "amount_formatted": format_minor(tx.amount_minor, tx.currency),
                    "idempotent_replay": False,
                }
                if idem_record_id is not None:
                    await complete_idempotency(
                        session, record_id=idem_record_id, resource_id=tx.id, status_code=200, response_body=resp
                    )
                await session.commit()
                return 200, resp
            except Exception:
                await session.rollback()
                raise

    status_code, payload = await run_with_deadlock_retry(_run)
    return JSONResponse(status_code=status_code, content=payload)
