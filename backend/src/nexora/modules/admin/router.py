import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Header, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.database import get_db
from nexora.core.enums import (
    ADMIN_ROLES,
    PRIVILEGED_FINANCE_ROLES,
    DiscrepancyResolutionStatus,
    DisputeStatus,
    EntryType,
    OutboxStatus,
    TransactionStatus,
    UserRole,
    WalletStatus,
)
from nexora.core.exceptions import ConflictError, InsufficientFundsError, NotFoundError, ValidationError
from nexora.core.money import format_minor
from nexora.modules.audit.models import AuditLog
from nexora.modules.audit.service import record_audit_log
from nexora.modules.auth.dependencies import AuthContext, require_roles
from nexora.modules.dispute.models import Dispute
from nexora.modules.idempotency.service import purge_expired_idempotency_records
from nexora.modules.ledger.models import LedgerEntry, LedgerTransaction
from nexora.modules.ledger.service import transition_transaction_status
from nexora.modules.merchant.models import Merchant
from nexora.modules.outbox.models import OutboxEvent
from nexora.modules.outbox.worker import flush_outbox_batch, outbox_dispatcher
from nexora.modules.reconciliation.models import ReconciliationDiscrepancy, ReconciliationRun
from nexora.modules.reconciliation.service import resolve_discrepancy, run_reconciliation
from nexora.modules.refund.models import Refund
from nexora.modules.refund.service import execute_refund
from nexora.modules.risk.models import RiskAssessment
from nexora.modules.transaction.router import build_transaction_detail
from nexora.modules.user.models import User
from nexora.modules.wallet.models import Wallet
from nexora.modules.wallet.service import serialize_wallet, update_wallet_limits, update_wallet_status

router = APIRouter(prefix="/admin", tags=["Admin Operations"])


class UpdateWalletStatusBody(BaseModel):
    status: WalletStatus
    reason: str = Field(min_length=3, max_length=255)


class AdminUpdateLimitsBody(BaseModel):
    per_transaction_limit_minor: int = Field(gt=0)
    daily_limit_minor: int = Field(gt=0)
    monthly_limit_minor: int = Field(gt=0)
    require_step_up_above_minor: int = Field(ge=0)


class UpdateUserRoleBody(BaseModel):
    role: UserRole
    reason: str = Field(min_length=3, max_length=255)


class ResolveDisputeBody(BaseModel):
    resolution: str = Field(pattern="^(UNDER_REVIEW|RESOLVED_REFUNDED|RESOLVED_REJECTED|CLOSED)$")
    resolution_note: str = Field(min_length=3, max_length=500)
    refund_amount_minor: int | None = Field(default=None, gt=0)


class ResolveDiscrepancyBody(BaseModel):
    action: str = Field(pattern="^(RECOVER|IGNORE|ESCALATE)$")
    note: str = Field(min_length=3, max_length=500)


class ToggleKafkaOutageBody(BaseModel):
    simulate_outage: bool


class UpdateMerchantStatusBody(BaseModel):
    status: str = Field(pattern="^(ACTIVE|SUSPENDED)$")
    reason: str = Field(min_length=3, max_length=255)


class ReverseTransactionBody(BaseModel):
    reason: str = Field(min_length=3, max_length=255)


@router.get("/overview")
async def admin_overview(
    auth: AuthContext = Depends(require_roles(*ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    users_count = int((await db.execute(select(func.count(User.id)))).scalar_one())
    wallets_count = int((await db.execute(select(func.count(Wallet.id)))).scalar_one())
    tx_total = int((await db.execute(select(func.count(LedgerTransaction.id)))).scalar_one())
    tx_failed = int(
        (
            await db.execute(
                select(func.count(LedgerTransaction.id)).where(
                    LedgerTransaction.status == TransactionStatus.FAILED.value
                )
            )
        ).scalar_one()
    )
    tx_pending = int(
        (
            await db.execute(
                select(func.count(LedgerTransaction.id)).where(
                    LedgerTransaction.status.in_(
                        [
                            TransactionStatus.PENDING.value,
                            TransactionStatus.PROCESSING.value,
                            TransactionStatus.UNKNOWN.value,
                        ]
                    )
                )
            )
        ).scalar_one()
    )
    open_disputes = int(
        (
            await db.execute(
                select(func.count(Dispute.id)).where(
                    Dispute.status.in_([DisputeStatus.OPEN.value, DisputeStatus.UNDER_REVIEW.value])
                )
            )
        ).scalar_one()
    )
    open_discrepancies = int(
        (
            await db.execute(
                select(func.count(ReconciliationDiscrepancy.id)).where(
                    ReconciliationDiscrepancy.resolution_status == DiscrepancyResolutionStatus.OPEN.value
                )
            )
        ).scalar_one()
    )
    outbox_pending = int(
        (
            await db.execute(
                select(func.count(OutboxEvent.id)).where(
                    OutboxEvent.status.in_([OutboxStatus.PENDING.value, OutboxStatus.RETRYING.value])
                )
            )
        ).scalar_one()
    )
    outbox_poison = int(
        (
            await db.execute(
                select(func.count(OutboxEvent.id)).where(OutboxEvent.status == OutboxStatus.POISON.value)
            )
        ).scalar_one()
    )
    ledger_sums = (
        await db.execute(
            select(
                func.coalesce(
                    func.sum(
                        case(
                            (LedgerEntry.entry_type == EntryType.DEBIT.value, LedgerEntry.amount_minor),
                            else_=0,
                        )
                    ),
                    0,
                ),
                func.coalesce(
                    func.sum(
                        case(
                            (LedgerEntry.entry_type == EntryType.CREDIT.value, LedgerEntry.amount_minor),
                            else_=0,
                        )
                    ),
                    0,
                ),
            )
        )
    ).one()
    global_debits = int(ledger_sums[0])
    global_credits = int(ledger_sums[1])

    return {
        "users_count": users_count,
        "wallets_count": wallets_count,
        "transactions_total": tx_total,
        "transactions_failed": tx_failed,
        "transactions_pending_or_unknown": tx_pending,
        "open_disputes": open_disputes,
        "open_reconciliation_discrepancies": open_discrepancies,
        "outbox_pending": outbox_pending,
        "outbox_poison": outbox_poison,
        "kafka_outage_simulated": outbox_dispatcher.simulate_kafka_outage,
        "global_ledger_integrity": {
            "total_debits_minor": global_debits,
            "total_credits_minor": global_credits,
            "is_zero_sum_balanced": global_debits == global_credits,
        },
    }


@router.get("/users")
async def admin_list_users(
    q: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    auth: AuthContext = Depends(require_roles(*ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(User).order_by(User.created_at.desc()).limit(limit)
    if q:
        term = f"%{q.strip()}%"
        stmt = (
            select(User)
            .where(or_(User.email.ilike(term), User.full_name.ilike(term), User.phone.ilike(term)))
            .order_by(User.created_at.desc())
            .limit(limit)
        )
    users = (await db.execute(stmt)).scalars().all()
    items = []
    for u in users:
        w_res = await db.execute(select(Wallet).where(Wallet.user_id == u.id))
        wallets = [await serialize_wallet(db, w) for w in w_res.scalars().all()]
        items.append(
            {
                "id": str(u.id),
                "email": u.email,
                "phone": u.phone,
                "full_name": u.full_name,
                "role": u.role,
                "status": u.status,
                "email_verified": u.email_verified,
                "phone_verified": u.phone_verified,
                "created_at": u.created_at.isoformat(),
                "wallets": wallets,
            }
        )
    return {"items": items}


@router.post("/users/{user_id}/role")
async def admin_update_user_role(
    user_id: uuid.UUID,
    body: UpdateUserRoleBody,
    auth: AuthContext = Depends(require_roles(UserRole.ADMIN, UserRole.SUPER_ADMIN)),
    db: AsyncSession = Depends(get_db),
):
    target = await db.get(User, user_id)
    if target is None:
        raise NotFoundError("USER_NOT_FOUND", "User not found.")
    prev = {"role": target.role}
    target.role = body.role.value
    await record_audit_log(
        db,
        actor_user_id=auth.user.id,
        actor_role=auth.user.role,
        action="USER_ROLE_CHANGED",
        target_type="USER",
        target_id=str(target.id),
        reason=body.reason,
        previous_state=prev,
        new_state={"role": target.role},
        ip_address=auth.ip_address,
    )
    await db.commit()
    return {"user_id": str(target.id), "role": target.role}


@router.post("/wallets/{wallet_id}/status")
async def admin_update_wallet_status(
    wallet_id: uuid.UUID,
    body: UpdateWalletStatusBody,
    auth: AuthContext = Depends(require_roles(*PRIVILEGED_FINANCE_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    wallet = await db.get(Wallet, wallet_id)
    if wallet is None:
        raise NotFoundError("WALLET_NOT_FOUND", "Wallet not found.")
    await update_wallet_status(
        db,
        wallet=wallet,
        new_status=body.status,
        reason=body.reason,
        actor_user_id=auth.user.id,
        actor_role=auth.user.role,
    )
    await db.commit()
    return await serialize_wallet(db, wallet)


@router.put("/wallets/{wallet_id}/limits")
async def admin_update_wallet_limits(
    wallet_id: uuid.UUID,
    body: AdminUpdateLimitsBody,
    auth: AuthContext = Depends(require_roles(*PRIVILEGED_FINANCE_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    wallet = await db.get(Wallet, wallet_id)
    if wallet is None:
        raise NotFoundError("WALLET_NOT_FOUND", "Wallet not found.")
    await update_wallet_limits(
        db,
        wallet=wallet,
        per_transaction_limit_minor=body.per_transaction_limit_minor,
        daily_limit_minor=body.daily_limit_minor,
        monthly_limit_minor=body.monthly_limit_minor,
        require_step_up_above_minor=body.require_step_up_above_minor,
        actor_user_id=auth.user.id,
        actor_role=auth.user.role,
    )
    await db.commit()
    return await serialize_wallet(db, wallet)


@router.get("/transactions")
async def admin_list_transactions(
    status: str | None = Query(default=None),
    tx_type: str | None = Query(default=None),
    q: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=300),
    auth: AuthContext = Depends(require_roles(*ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(LedgerTransaction)
    if status:
        stmt = stmt.where(LedgerTransaction.status == status.upper())
    if tx_type:
        stmt = stmt.where(LedgerTransaction.tx_type == tx_type.upper())
    if q:
        term = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(
                LedgerTransaction.reference.ilike(term),
                LedgerTransaction.external_reference.ilike(term),
                LedgerTransaction.description.ilike(term),
            )
        )
    res = await db.execute(stmt.order_by(LedgerTransaction.created_at.desc()).limit(limit))
    return {
        "items": [
            {
                "id": str(t.id),
                "reference": t.reference,
                "tx_type": t.tx_type,
                "status": t.status,
                "currency": t.currency,
                "amount_minor": t.amount_minor,
                "amount_formatted": format_minor(t.amount_minor, t.currency),
                "refunded_amount_minor": t.refunded_amount_minor,
                "source_wallet_id": str(t.source_wallet_id) if t.source_wallet_id else None,
                "destination_wallet_id": str(t.destination_wallet_id) if t.destination_wallet_id else None,
                "external_reference": t.external_reference,
                "description": t.description,
                "created_at": t.created_at.isoformat(),
            }
            for t in res.scalars().all()
        ]
    }


@router.get("/transactions/{transaction_id}")
async def admin_inspect_transaction(
    transaction_id: uuid.UUID,
    auth: AuthContext = Depends(require_roles(*ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    tx = await db.get(LedgerTransaction, transaction_id)
    if tx is None:
        raise NotFoundError("TRANSACTION_NOT_FOUND", "Transaction not found.")
    return await build_transaction_detail(db, tx=tx, my_wallet_ids=set())


@router.post("/transactions/{transaction_id}/reverse", status_code=201)
async def admin_reverse_transaction(
    transaction_id: uuid.UUID,
    body: ReverseTransactionBody,
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
    auth: AuthContext = Depends(require_roles(*PRIVILEGED_FINANCE_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    """
    Reverse full remaining refundable amount for a posted transaction via compensating entries.
    Rejects cleanly with HTTP 409 if the recipient has already spent the funds and records the attempt.
    """
    tx = await db.get(LedgerTransaction, transaction_id)
    if tx is None:
        raise NotFoundError("TRANSACTION_NOT_FOUND", "Transaction not found.")
    tx_id = tx.id
    actor_user_id = auth.user.id
    actor_role = auth.user.role
    client_ip = auth.ip_address
    remaining = tx.amount_minor - tx.refunded_amount_minor
    if tx.status in (TransactionStatus.REVERSED.value, TransactionStatus.REFUNDED.value) or remaining <= 0:
        raise ConflictError("TRANSACTION_ALREADY_REVERSED", "Transaction has already been fully refunded or reversed.")

    try:
        status_code, resp = await execute_refund(
            db,
            actor=auth.user,
            idempotency_key=idempotency_key,
            original_transaction_id=tx_id,
            amount_minor=remaining,
            reason=body.reason,
        )
    except InsufficientFundsError as exc:
        await db.rollback()
        await record_audit_log(
            db,
            actor_user_id=actor_user_id,
            actor_role=actor_role,
            action="ADMIN_REVERSAL_REJECTED_INSUFFICIENT_FUNDS",
            target_type="TRANSACTION",
            target_id=str(tx_id),
            reason=body.reason,
            new_state={"error": exc.code, "details": exc.details},
            ip_address=client_ip,
        )
        await db.commit()
        raise

    if not resp.get("idempotent_replay"):
        await record_audit_log(
            db,
            actor_user_id=actor_user_id,
            actor_role=actor_role,
            action="ADMIN_TRANSACTION_REVERSED",
            target_type="TRANSACTION",
            target_id=str(tx_id),
            reason=body.reason,
            new_state={"refund_reference": resp["refund_reference"], "amount_minor": remaining},
            ip_address=client_ip,
        )
    await db.commit()
    return JSONResponse(status_code=status_code, content=resp)


@router.post("/maintenance/purge-idempotency")
async def admin_purge_expired_idempotency(
    auth: AuthContext = Depends(require_roles(*PRIVILEGED_FINANCE_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    purged = await purge_expired_idempotency_records(db)
    await record_audit_log(
        db,
        actor_user_id=auth.user.id,
        actor_role=auth.user.role,
        action="IDEMPOTENCY_PURGE_EXECUTED",
        target_type="SYSTEM",
        target_id="idempotency_records",
        new_state={"purged_count": purged},
        ip_address=auth.ip_address,
    )
    await db.commit()
    return {"purged_count": purged}


@router.get("/risk-assessments")
async def admin_list_risk_assessments(
    decision: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=200),
    auth: AuthContext = Depends(require_roles(*ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(RiskAssessment)
    if decision:
        stmt = stmt.where(RiskAssessment.decision == decision.upper())
    res = await db.execute(stmt.order_by(RiskAssessment.created_at.desc()).limit(limit))
    return {
        "items": [
            {
                "id": str(r.id),
                "user_id": str(r.user_id),
                "wallet_id": str(r.wallet_id),
                "operation": r.operation,
                "amount_minor": r.amount_minor,
                "amount_formatted": format_minor(r.amount_minor, r.currency),
                "currency": r.currency,
                "decision": r.decision,
                "risk_score": r.risk_score,
                "reason_codes": r.reason_codes,
                "transaction_id": str(r.transaction_id) if r.transaction_id else None,
                "reviewed_by_admin_id": str(r.reviewed_by_admin_id) if r.reviewed_by_admin_id else None,
                "review_note": r.review_note,
                "created_at": r.created_at.isoformat(),
            }
            for r in res.scalars().all()
        ]
    }


class ReviewRiskBody(BaseModel):
    review_note: str = Field(min_length=3, max_length=255)


@router.post("/risk-assessments/{assessment_id}/review")
async def admin_review_risk_assessment(
    assessment_id: uuid.UUID,
    body: ReviewRiskBody,
    auth: AuthContext = Depends(require_roles(*PRIVILEGED_FINANCE_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    ra = await db.get(RiskAssessment, assessment_id)
    if ra is None:
        raise NotFoundError("RISK_ASSESSMENT_NOT_FOUND", "Risk assessment not found.")
    ra.reviewed_by_admin_id = auth.user.id
    ra.review_note = body.review_note.strip()
    await record_audit_log(
        db,
        actor_user_id=auth.user.id,
        actor_role=auth.user.role,
        action="RISK_ASSESSMENT_REVIEWED",
        target_type="RISK_ASSESSMENT",
        target_id=str(ra.id),
        reason=ra.review_note,
    )
    await db.commit()
    return {"id": str(ra.id), "reviewed_by_admin_id": str(ra.reviewed_by_admin_id), "review_note": ra.review_note}


@router.get("/disputes")
async def admin_list_disputes(
    status: str | None = Query(default=None),
    auth: AuthContext = Depends(require_roles(*ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(Dispute)
    if status:
        stmt = stmt.where(Dispute.status == status.upper())
    res = await db.execute(stmt.order_by(Dispute.created_at.desc()).limit(100))
    return {
        "items": [
            {
                "id": str(d.id),
                "reference": d.reference,
                "transaction_id": str(d.transaction_id),
                "raised_by_user_id": str(d.raised_by_user_id),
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


@router.post("/disputes/{dispute_id}/resolve")
async def admin_resolve_dispute(
    dispute_id: uuid.UUID,
    body: ResolveDisputeBody,
    auth: AuthContext = Depends(require_roles(*PRIVILEGED_FINANCE_ROLES, UserRole.SUPPORT_AGENT)),
    db: AsyncSession = Depends(get_db),
):
    dispute = await db.get(Dispute, dispute_id)
    if dispute is None:
        raise NotFoundError("DISPUTE_NOT_FOUND", "Dispute not found.")
    if dispute.status in (
        DisputeStatus.RESOLVED_REFUNDED.value,
        DisputeStatus.RESOLVED_REJECTED.value,
        DisputeStatus.CLOSED.value,
    ):
        raise ConflictError("DISPUTE_ALREADY_CLOSED", f"Dispute is already '{dispute.status}'.")

    prev_status = dispute.status
    tx = await db.get(LedgerTransaction, dispute.transaction_id)
    assert tx is not None

    if body.resolution == DisputeStatus.RESOLVED_REFUNDED.value:
        if auth.role not in PRIVILEGED_FINANCE_ROLES:
            raise ValidationError("FINANCE_ROLE_REQUIRED", "Only finance/admin roles can authorize dispute refunds.")
        refund_amt = body.refund_amount_minor or (tx.amount_minor - tx.refunded_amount_minor)
        _, ref_payload = await execute_refund(
            db,
            actor=auth.user,
            idempotency_key=f"dispute-refund-{dispute.id}",
            original_transaction_id=tx.id,
            amount_minor=refund_amt,
            reason=f"Dispute {dispute.reference} resolved with refund: {body.resolution_note}",
        )
        dispute.linked_refund_id = uuid.UUID(ref_payload["refund_id"])
    elif body.resolution == DisputeStatus.RESOLVED_REJECTED.value and tx.status == TransactionStatus.DISPUTED.value:
        await transition_transaction_status(
            db,
            transaction=tx,
            to_status=TransactionStatus.SUCCEEDED,
            reason=f"Dispute {dispute.reference} rejected",
            actor_id=auth.user.id,
        )

    dispute.status = body.resolution
    dispute.resolution_note = body.resolution_note
    dispute.resolved_by_user_id = auth.user.id
    if body.resolution != DisputeStatus.UNDER_REVIEW.value:
        dispute.resolved_at = datetime.now(UTC)

    await record_audit_log(
        db,
        actor_user_id=auth.user.id,
        actor_role=auth.user.role,
        action="DISPUTE_UPDATED",
        target_type="DISPUTE",
        target_id=str(dispute.id),
        reason=body.resolution_note,
        previous_state={"status": prev_status},
        new_state={"status": dispute.status},
    )
    await db.commit()
    return {
        "id": str(dispute.id),
        "status": dispute.status,
        "resolution_note": dispute.resolution_note,
        "linked_refund_id": str(dispute.linked_refund_id) if dispute.linked_refund_id else None,
    }


@router.get("/refunds")
async def admin_list_refunds(
    auth: AuthContext = Depends(require_roles(*ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    res = await db.execute(select(Refund).order_by(Refund.created_at.desc()).limit(100))
    return {
        "items": [
            {
                "id": str(r.id),
                "reference": r.reference,
                "original_transaction_id": str(r.original_transaction_id),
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


@router.post("/merchants/{merchant_id}/status")
async def admin_update_merchant_status(
    merchant_id: uuid.UUID,
    body: UpdateMerchantStatusBody,
    auth: AuthContext = Depends(require_roles(*PRIVILEGED_FINANCE_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    m = await db.get(Merchant, merchant_id)
    if m is None:
        raise NotFoundError("MERCHANT_NOT_FOUND", "Merchant not found.")
    prev = m.status
    m.status = body.status
    await record_audit_log(
        db,
        actor_user_id=auth.user.id,
        actor_role=auth.user.role,
        action="MERCHANT_STATUS_UPDATED",
        target_type="MERCHANT",
        target_id=str(m.id),
        reason=body.reason,
        previous_state={"status": prev},
        new_state={"status": m.status},
    )
    await db.commit()
    return {"id": str(m.id), "status": m.status}


@router.post("/reconciliation/run")
async def admin_run_reconciliation(
    auth: AuthContext = Depends(require_roles(*PRIVILEGED_FINANCE_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    report = await run_reconciliation(db, triggered_by_user_id=auth.user.id)
    await db.commit()
    return report


@router.get("/reconciliation/runs")
async def admin_list_reconciliation_runs(
    auth: AuthContext = Depends(require_roles(*ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    res = await db.execute(select(ReconciliationRun).order_by(ReconciliationRun.started_at.desc()).limit(30))
    return {
        "items": [
            {
                "id": str(r.id),
                "status": r.status,
                "total_checked": r.total_checked,
                "matched_count": r.matched_count,
                "unmatched_count": r.unmatched_count,
                "amount_mismatch_count": r.amount_mismatch_count,
                "status_mismatch_count": r.status_mismatch_count,
                "details": r.details_json,
                "started_at": r.started_at.isoformat(),
                "completed_at": r.completed_at.isoformat() if r.completed_at else None,
            }
            for r in res.scalars().all()
        ]
    }


@router.get("/reconciliation/discrepancies")
async def admin_list_discrepancies(
    resolution_status: str | None = Query(default=None),
    auth: AuthContext = Depends(require_roles(*ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(ReconciliationDiscrepancy)
    if resolution_status:
        stmt = stmt.where(ReconciliationDiscrepancy.resolution_status == resolution_status.upper())
    res = await db.execute(stmt.order_by(ReconciliationDiscrepancy.created_at.desc()).limit(100))
    return {
        "items": [
            {
                "id": str(d.id),
                "run_id": str(d.run_id),
                "provider_reference": d.provider_reference,
                "internal_transaction_id": str(d.internal_transaction_id) if d.internal_transaction_id else None,
                "discrepancy_type": d.discrepancy_type,
                "provider_status": d.provider_status,
                "internal_status": d.internal_status,
                "provider_amount_minor": d.provider_amount_minor,
                "internal_amount_minor": d.internal_amount_minor,
                "currency": d.currency,
                "resolution_status": d.resolution_status,
                "resolution_note": d.resolution_note,
                "created_at": d.created_at.isoformat(),
                "resolved_at": d.resolved_at.isoformat() if d.resolved_at else None,
            }
            for d in res.scalars().all()
        ]
    }


@router.post("/reconciliation/discrepancies/{discrepancy_id}/resolve")
async def admin_resolve_discrepancy(
    discrepancy_id: uuid.UUID,
    body: ResolveDiscrepancyBody,
    auth: AuthContext = Depends(require_roles(*PRIVILEGED_FINANCE_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    result = await resolve_discrepancy(
        db,
        discrepancy_id=discrepancy_id,
        action=body.action,
        note=body.note,
        actor_user_id=auth.user.id,
        actor_role=auth.user.role,
    )
    await db.commit()
    return result


@router.get("/outbox")
async def admin_list_outbox(
    status: str | None = Query(default=None),
    auth: AuthContext = Depends(require_roles(*ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(OutboxEvent)
    if status:
        stmt = stmt.where(OutboxEvent.status == status.upper())
    res = await db.execute(stmt.order_by(OutboxEvent.created_at.desc()).limit(100))
    return {
        "simulate_kafka_outage": outbox_dispatcher.simulate_kafka_outage,
        "items": [
            {
                "id": str(e.id),
                "aggregate_type": e.aggregate_type,
                "aggregate_id": e.aggregate_id,
                "event_type": e.event_type,
                "topic": e.topic,
                "status": e.status,
                "retry_count": e.retry_count,
                "delivery_channel": e.delivery_channel,
                "last_error": e.last_error,
                "created_at": e.created_at.isoformat(),
                "published_at": e.published_at.isoformat() if e.published_at else None,
            }
            for e in res.scalars().all()
        ],
    }


@router.post("/outbox/flush")
async def admin_flush_outbox(auth: AuthContext = Depends(require_roles(*PRIVILEGED_FINANCE_ROLES))):
    return await flush_outbox_batch(limit=100)


@router.post("/outbox/{event_id}/retry")
async def admin_retry_poison_outbox(
    event_id: uuid.UUID,
    auth: AuthContext = Depends(require_roles(*PRIVILEGED_FINANCE_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    ev = await db.get(OutboxEvent, event_id)
    if ev is None:
        raise NotFoundError("OUTBOX_EVENT_NOT_FOUND", "Outbox event not found.")
    ev.status = OutboxStatus.PENDING.value
    ev.retry_count = 0
    ev.next_retry_at = datetime.now(UTC)
    ev.last_error = None
    await db.commit()
    return await flush_outbox_batch(limit=10)


@router.post("/outbox/simulate-outage")
async def admin_toggle_kafka_outage(
    body: ToggleKafkaOutageBody,
    auth: AuthContext = Depends(require_roles(*PRIVILEGED_FINANCE_ROLES)),
):
    outbox_dispatcher.simulate_kafka_outage = body.simulate_outage
    return {"simulate_kafka_outage": outbox_dispatcher.simulate_kafka_outage}


@router.get("/audit-logs")
async def admin_list_audit_logs(
    limit: int = Query(default=100, ge=1, le=300),
    auth: AuthContext = Depends(require_roles(*ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    res = await db.execute(select(AuditLog).order_by(AuditLog.created_at.desc()).limit(limit))
    return {
        "items": [
            {
                "id": str(a.id),
                "actor_user_id": str(a.actor_user_id) if a.actor_user_id else None,
                "actor_role": a.actor_role,
                "action": a.action,
                "target_type": a.target_type,
                "target_id": a.target_id,
                "reason": a.reason,
                "previous_state": a.previous_state,
                "new_state": a.new_state,
                "request_id": a.request_id,
                "ip_address": a.ip_address,
                "created_at": a.created_at.isoformat(),
            }
            for a in res.scalars().all()
        ]
    }
