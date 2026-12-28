import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.enums import (
    PRIVILEGED_FINANCE_ROLES,
    EntryType,
    RefundStatus,
    SpendingCategory,
    TransactionStatus,
    TransactionType,
    UserRole,
)
from nexora.core.exceptions import (
    AuthorizationError,
    ConflictError,
    LedgerInvariantError,
    NotFoundError,
    ValidationError,
)
from nexora.core.money import format_minor, validate_positive_minor
from nexora.modules.idempotency.service import acquire_idempotency, complete_idempotency
from nexora.modules.ledger.models import LedgerTransaction
from nexora.modules.ledger.service import (
    LedgerLeg,
    OutboxEventSpec,
    generate_reference,
    get_wallet_accounts,
    post_double_entry_transaction,
    transition_transaction_status,
)
from nexora.modules.refund.models import Refund
from nexora.modules.user.models import User
from nexora.modules.wallet.models import Wallet


async def execute_refund(
    session: AsyncSession,
    *,
    actor: User,
    idempotency_key: str,
    original_transaction_id: uuid.UUID,
    amount_minor: int,
    reason: str,
    allow_approver_execution: bool = False,
) -> tuple[int, dict[str, Any]]:
    validate_positive_minor(amount_minor)
    idem = await acquire_idempotency(
        session,
        user_id=actor.id,
        operation="REFUND",
        idempotency_key=idempotency_key,
        payload={
            "original_transaction_id": str(original_transaction_id),
            "amount_minor": amount_minor,
            "reason": reason,
        },
    )
    if not idem.is_new and idem.replay_body is not None:
        return idem.replay_status_code or 200, {**idem.replay_body, "idempotent_replay": True}

    orig_res = await session.execute(
        select(LedgerTransaction)
        .where(LedgerTransaction.id == original_transaction_id)
        .with_for_update()
    )
    orig = orig_res.scalar_one_or_none()
    if orig is None:
        raise NotFoundError("TRANSACTION_NOT_FOUND", "Original transaction not found.")
    if orig.tx_type not in (
        TransactionType.MERCHANT_PAYMENT.value,
        TransactionType.TRANSFER.value,
        TransactionType.HOLD_CAPTURE.value,
    ):
        raise ValidationError(
            "REFUND_UNSUPPORTED_TX_TYPE",
            f"Transactions of type '{orig.tx_type}' cannot be refunded via wallet refund.",
        )
    if orig.status not in (
        TransactionStatus.SUCCEEDED.value,
        TransactionStatus.PARTIALLY_REFUNDED.value,
        TransactionStatus.DISPUTED.value,
    ):
        raise ConflictError(
            "TRANSACTION_NOT_REFUNDABLE",
            f"Transaction in status '{orig.status}' is not eligible for refund.",
        )

    if orig.source_wallet_id is None or orig.destination_wallet_id is None:
        raise LedgerInvariantError(
            "Original transaction is missing source or destination wallet references.",
        )
    dest_wallet = await session.get(Wallet, orig.destination_wallet_id)
    src_wallet = await session.get(Wallet, orig.source_wallet_id)
    if dest_wallet is None or src_wallet is None:
        raise NotFoundError("WALLET_NOT_FOUND", "Originating transfer wallets could not be found.")

    is_admin = actor.role in {r.value for r in PRIVILEGED_FINANCE_ROLES} or (
        allow_approver_execution and actor.role == UserRole.APPROVER.value
    )
    if not is_admin and dest_wallet.user_id != actor.id:
        raise AuthorizationError(
            "FORBIDDEN_REFUND",
            "Only the recipient/merchant or an authorized finance admin can issue a refund.",
        )

    remaining_refundable = orig.amount_minor - orig.refunded_amount_minor
    if amount_minor > remaining_refundable:
        raise ValidationError(
            "REFUND_EXCEEDS_REMAINING",
            f"Refund amount {amount_minor} exceeds remaining refundable amount {remaining_refundable}.",
            details={
                "original_amount_minor": orig.amount_minor,
                "already_refunded_minor": orig.refunded_amount_minor,
                "remaining_refundable_minor": remaining_refundable,
            },
        )

    dest_avail, _ = await get_wallet_accounts(session, dest_wallet.id)
    src_avail, _ = await get_wallet_accounts(session, src_wallet.id)

    refund_ref = generate_reference("RFD")
    refund_tx = await post_double_entry_transaction(
        session,
        tx_type=TransactionType.REFUND,
        status=TransactionStatus.SUCCEEDED,
        currency=orig.currency,
        amount_minor=amount_minor,
        legs=[
            LedgerLeg(
                account_id=dest_avail.id,
                entry_type=EntryType.DEBIT,
                amount_minor=amount_minor,
                description=f"Refund debited for {orig.reference}",
            ),
            LedgerLeg(
                account_id=src_avail.id,
                entry_type=EntryType.CREDIT,
                amount_minor=amount_minor,
                description=f"Refund credited for {orig.reference}",
            ),
        ],
        initiator_user_id=actor.id,
        source_wallet_id=dest_wallet.id,
        destination_wallet_id=src_wallet.id,
        related_transaction_id=orig.id,
        category=SpendingCategory.REFUND.value,
        description=f"Refund for {orig.reference}: {reason.strip()}",
        metadata={
            "original_transaction_id": str(orig.id),
            "original_reference": orig.reference,
            "refund_reference": refund_ref,
        },
        actor_id=actor.id,
        transition_reason=f"Compensating refund posted ({refund_ref})",
        outbox_spec=OutboxEventSpec(
            aggregate_type="REFUND",
            event_type="REFUND_COMPLETED",
            topic="nexora.events.refunds",
            partition_key=str(src_wallet.id),
            payload={
                "refund_reference": refund_ref,
                "original_transaction_id": str(orig.id),
                "payer_user_id": str(src_wallet.user_id),
                "merchant_user_id": str(dest_wallet.user_id),
                "amount_formatted": format_minor(amount_minor, orig.currency),
                "reason": reason.strip(),
            },
        ),
    )

    orig.refunded_amount_minor += amount_minor
    target_status = (
        TransactionStatus.REFUNDED
        if orig.refunded_amount_minor >= orig.amount_minor
        else TransactionStatus.PARTIALLY_REFUNDED
    )
    await transition_transaction_status(
        session,
        transaction=orig,
        to_status=target_status,
        reason=f"Refund {refund_ref} applied ({amount_minor} minor)",
        actor_id=actor.id,
    )

    refund_rec = Refund(
        reference=refund_ref,
        original_transaction_id=orig.id,
        refund_transaction_id=refund_tx.id,
        initiated_by_user_id=actor.id,
        amount_minor=amount_minor,
        currency=orig.currency,
        reason=reason.strip(),
        status=RefundStatus.SUCCEEDED.value,
        created_at=datetime.now(UTC),
    )
    session.add(refund_rec)
    await session.flush()

    resp = {
        "refund_id": str(refund_rec.id),
        "refund_reference": refund_rec.reference,
        "original_transaction_id": str(orig.id),
        "original_transaction_status": orig.status,
        "refund_transaction_id": str(refund_tx.id),
        "amount_minor": amount_minor,
        "amount_formatted": format_minor(amount_minor, orig.currency),
        "remaining_refundable_minor": orig.amount_minor - orig.refunded_amount_minor,
        "currency": orig.currency,
        "status": refund_rec.status,
        "created_at": refund_rec.created_at.isoformat(),
        "idempotent_replay": False,
    }
    await complete_idempotency(
        session,
        record_id=idem.record.id,
        resource_id=refund_rec.id,
        status_code=201,
        response_body=resp,
    )
    return 201, resp
