import uuid

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.database import get_db
from nexora.core.enums import DisputeStatus, TransactionStatus
from nexora.core.exceptions import AuthorizationError, ConflictError, NotFoundError
from nexora.modules.audit.service import record_audit_log
from nexora.modules.auth.dependencies import AuthContext, get_current_auth
from nexora.modules.dispute.models import Dispute
from nexora.modules.ledger.models import LedgerTransaction
from nexora.modules.ledger.service import (
    append_outbox_event,
    generate_reference,
    transition_transaction_status,
)
from nexora.modules.wallet.models import Wallet

router = APIRouter(prefix="/disputes", tags=["Disputes"])


class CreateDisputeRequest(BaseModel):
    transaction_id: uuid.UUID
    reason_code: str = Field(min_length=3, max_length=64)
    description: str = Field(min_length=5, max_length=1000)


@router.get("")
async def list_my_disputes(
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    res = await db.execute(
        select(Dispute)
        .where(Dispute.raised_by_user_id == auth.user.id)
        .order_by(Dispute.created_at.desc())
    )
    return {
        "items": [
            {
                "id": str(d.id),
                "reference": d.reference,
                "transaction_id": str(d.transaction_id),
                "reason_code": d.reason_code,
                "description": d.description,
                "status": d.status,
                "resolution_note": d.resolution_note,
                "linked_refund_id": str(d.linked_refund_id) if d.linked_refund_id else None,
                "created_at": d.created_at.isoformat(),
                "resolved_at": d.resolved_at.isoformat() if d.resolved_at else None,
            }
            for d in res.scalars().all()
        ]
    }


@router.post("", status_code=201)
async def raise_dispute(
    body: CreateDisputeRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    tx_res = await db.execute(
        select(LedgerTransaction).where(LedgerTransaction.id == body.transaction_id).with_for_update()
    )
    tx = tx_res.scalar_one_or_none()
    if tx is None:
        raise NotFoundError("TRANSACTION_NOT_FOUND", "Transaction not found.")

    w_res = await db.execute(select(Wallet.id).where(Wallet.user_id == auth.user.id))
    my_wallets = set(w_res.scalars().all())
    if (
        tx.initiator_user_id != auth.user.id
        and tx.source_wallet_id not in my_wallets
        and tx.destination_wallet_id not in my_wallets
    ):
        raise AuthorizationError("FORBIDDEN", "You cannot dispute a transaction you are not party to.")

    existing = await db.execute(
        select(Dispute).where(
            Dispute.transaction_id == tx.id,
            Dispute.status.in_([DisputeStatus.OPEN.value, DisputeStatus.UNDER_REVIEW.value]),
        )
    )
    if existing.scalar_one_or_none() is not None:
        raise ConflictError("DISPUTE_ALREADY_OPEN", "An open dispute already exists for this transaction.")

    dispute = Dispute(
        reference=generate_reference("DSP"),
        transaction_id=tx.id,
        raised_by_user_id=auth.user.id,
        reason_code=body.reason_code.strip().upper(),
        description=body.description.strip(),
        status=DisputeStatus.OPEN.value,
    )
    db.add(dispute)
    if tx.status == TransactionStatus.SUCCEEDED.value:
        await transition_transaction_status(
            db,
            transaction=tx,
            to_status=TransactionStatus.DISPUTED,
            reason=f"Customer raised dispute {dispute.reference}",
            actor_id=auth.user.id,
        )
    await db.flush()

    append_outbox_event(
        db,
        aggregate_type="DISPUTE",
        aggregate_id=str(dispute.id),
        event_type="DISPUTE_RAISED",
        topic="nexora.events.disputes",
        partition_key=str(tx.id),
        payload={
            "dispute_id": str(dispute.id),
            "reference": dispute.reference,
            "transaction_id": str(tx.id),
            "user_id": str(auth.user.id),
            "reason_code": dispute.reason_code,
        },
    )
    await record_audit_log(
        db,
        actor_user_id=auth.user.id,
        actor_role=auth.user.role,
        action="DISPUTE_RAISED",
        target_type="DISPUTE",
        target_id=str(dispute.id),
        reason=dispute.reason_code,
    )
    await db.commit()
    return {
        "id": str(dispute.id),
        "reference": dispute.reference,
        "transaction_id": str(dispute.transaction_id),
        "reason_code": dispute.reason_code,
        "description": dispute.description,
        "status": dispute.status,
        "created_at": dispute.created_at.isoformat(),
    }
