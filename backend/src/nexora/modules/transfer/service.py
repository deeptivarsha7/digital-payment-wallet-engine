import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.enums import (
    EntryType,
    SpendingCategory,
    TransactionStatus,
    TransactionType,
    WalletStatus,
)
from nexora.core.exceptions import ConflictError, NotFoundError, ValidationError
from nexora.core.money import format_minor, validate_currency, validate_positive_minor
from nexora.core.rate_limit import rate_limiter
from nexora.modules.analytics.budget_alerts import evaluate_budget_thresholds
from nexora.modules.contacts.models import Beneficiary
from nexora.modules.idempotency.service import acquire_idempotency, complete_idempotency
from nexora.modules.ledger.service import (
    LedgerLeg,
    OutboxEventSpec,
    get_wallet_accounts,
    post_double_entry_transaction,
)
from nexora.modules.risk.service import evaluate_outgoing_risk
from nexora.modules.user.models import User
from nexora.modules.user.resolver import resolve_user_by_identifier
from nexora.modules.wallet.service import (
    ensure_user_wallet_for_currency,
    get_default_wallet_for_user,
    get_owned_wallet,
)


async def execute_p2p_transfer(
    session: AsyncSession,
    *,
    sender_user: User,
    idempotency_key: str,
    amount_minor: int,
    currency: str,
    recipient_id: uuid.UUID | None = None,
    recipient_email: str | None = None,
    recipient_identifier: str | None = None,
    source_wallet_id: uuid.UUID | None = None,
    description: str | None = None,
    category: str = SpendingCategory.TRANSFERS.value,
    step_up_verified: bool = False,
    operation_name: str = "P2P_TRANSFER",
    bypass_risk_velocity: bool = False,
) -> tuple[int, dict[str, Any]]:
    """Execute an idempotent, risk-checked, double-entry P2P wallet transfer."""
    spec = validate_currency(currency)
    validate_positive_minor(amount_minor)

    if recipient_id is None and not recipient_email and not recipient_identifier:
        raise ValidationError(
            "RECIPIENT_REQUIRED",
            "Specify recipient_id, recipient_email, or recipient_identifier (@handle, phone, or email).",
        )

    payload_for_hash: dict[str, Any] = {
        "recipient_id": str(recipient_id) if recipient_id else None,
        "recipient_email": recipient_email.strip().lower() if recipient_email else None,
        "source_wallet_id": str(source_wallet_id) if source_wallet_id else None,
        "amount_minor": amount_minor,
        "currency": spec.code,
        "category": category,
        "description": description or "",
    }
    if recipient_identifier:
        payload_for_hash["recipient_identifier"] = recipient_identifier.strip().lower()

    idem = await acquire_idempotency(
        session,
        user_id=sender_user.id,
        operation=operation_name,
        idempotency_key=idempotency_key,
        payload=payload_for_hash,
    )
    if not idem.is_new and idem.replay_body is not None:
        return idem.replay_status_code or 200, {**idem.replay_body, "idempotent_replay": True}

    recipient = await resolve_user_by_identifier(
        session,
        user_id=recipient_id,
        email=recipient_email,
        identifier=recipient_identifier,
    )

    if recipient is None:
        raise NotFoundError("RECIPIENT_NOT_FOUND", "Recipient user does not exist.")
    if recipient.id == sender_user.id:
        raise ValidationError("SELF_TRANSFER_NOT_ALLOWED", "Sender and recipient cannot be the same user.")
    if recipient.status != "ACTIVE":
        raise ConflictError("RECIPIENT_UNAVAILABLE", "Recipient account is not active.")

    if source_wallet_id is not None:
        sender_wallet = await get_owned_wallet(session, wallet_id=source_wallet_id, user_id=sender_user.id)
        if sender_wallet.currency != spec.code:
            raise ValidationError(
                "CURRENCY_MISMATCH",
                f"Source wallet currency {sender_wallet.currency} does not match transfer currency {spec.code}.",
            )
    else:
        sender_wallet = await get_default_wallet_for_user(
            session, user_id=sender_user.id, currency=spec.code
        )

    recipient_wallet = await ensure_user_wallet_for_currency(
        session, user_id=recipient.id, currency=spec.code
    )
    if recipient_wallet.status != WalletStatus.ACTIVE.value:
        raise ConflictError(
            "RECIPIENT_WALLET_UNAVAILABLE",
            f"Recipient wallet in status '{recipient_wallet.status}' cannot receive funds.",
        )

    risk_res = await evaluate_outgoing_risk(
        session,
        user_id=sender_user.id,
        wallet=sender_wallet,
        operation="TRANSFER" if not bypass_risk_velocity else "RECURRING_TRANSFER",
        amount_minor=amount_minor,
        currency=spec.code,
        destination_wallet_id=recipient_wallet.id,
        step_up_verified=step_up_verified,
        enforce=True,
    )

    sender_avail, _ = await get_wallet_accounts(session, sender_wallet.id)
    recipient_avail, _ = await get_wallet_accounts(session, recipient_wallet.id)

    clean_desc = (description or f"Transfer to {recipient.full_name}").strip()
    tx = await post_double_entry_transaction(
        session,
        tx_type=TransactionType.TRANSFER,
        status=TransactionStatus.SUCCEEDED,
        currency=spec.code,
        amount_minor=amount_minor,
        legs=[
            LedgerLeg(
                account_id=sender_avail.id,
                entry_type=EntryType.DEBIT,
                amount_minor=amount_minor,
                description=f"Transfer sent to {recipient.full_name}",
            ),
            LedgerLeg(
                account_id=recipient_avail.id,
                entry_type=EntryType.CREDIT,
                amount_minor=amount_minor,
                description=f"Transfer received from {sender_user.full_name}",
            ),
        ],
        initiator_user_id=sender_user.id,
        source_wallet_id=sender_wallet.id,
        destination_wallet_id=recipient_wallet.id,
        category=category,
        description=clean_desc,
        metadata={
            "sender_name": sender_user.full_name,
            "sender_email": sender_user.email,
            "recipient_id": str(recipient.id),
            "recipient_name": recipient.full_name,
            "recipient_email": recipient.email,
            "risk_assessment_id": str(risk_res.assessment.id),
        },
        actor_id=sender_user.id,
        transition_reason="Atomic P2P transfer committed",
        outbox_spec=OutboxEventSpec(
            aggregate_type="TRANSFER",
            event_type="TRANSFER_COMPLETED",
            topic="nexora.events.transfers",
            partition_key=str(sender_wallet.id),
            payload={
                "sender_user_id": str(sender_user.id),
                "sender_name": sender_user.full_name,
                "recipient_user_id": str(recipient.id),
                "recipient_name": recipient.full_name,
                "source_wallet_id": str(sender_wallet.id),
                "destination_wallet_id": str(recipient_wallet.id),
                "amount_formatted": format_minor(amount_minor, spec.code),
                "description": clean_desc,
            },
        ),
    )

    risk_res.assessment.transaction_id = tx.id
    await evaluate_budget_thresholds(
        session,
        user_id=sender_user.id,
        currency=spec.code,
        category=category,
    )
    await session.execute(
        update(Beneficiary)
        .where(
            Beneficiary.user_id == sender_user.id,
            Beneficiary.beneficiary_user_id == recipient.id,
        )
        .values(last_paid_at=datetime.now(UTC))
    )
    response_body = {
        "transaction_id": str(tx.id),
        "reference": tx.reference,
        "status": tx.status,
        "tx_type": tx.tx_type,
        "currency": tx.currency,
        "amount_minor": tx.amount_minor,
        "amount_formatted": format_minor(tx.amount_minor, tx.currency),
        "source_wallet_id": str(sender_wallet.id),
        "destination_wallet_id": str(recipient_wallet.id),
        "recipient": {
            "id": str(recipient.id),
            "full_name": recipient.full_name,
            "email": recipient.email,
            "pay_handle": recipient.pay_handle,
        },
        "risk_decision": risk_res.decision.value,
        "description": clean_desc,
        "created_at": tx.created_at.isoformat(),
        "idempotent_replay": False,
    }
    await complete_idempotency(
        session,
        record_id=idem.record.id,
        resource_id=tx.id,
        status_code=201,
        response_body=response_body,
    )
    await rate_limiter.record_velocity_event(f"tx:{sender_user.id}", window_seconds=60)
    return 201, response_body
