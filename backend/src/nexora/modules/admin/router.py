import csv
import hashlib
import io
import secrets
import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Header, Query
from fastapi.responses import JSONResponse, Response
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.config import get_settings
from nexora.core.database import get_db
from nexora.core.enums import (
    ADMIN_ROLES,
    PRIVILEGED_FINANCE_ROLES,
    AdminApprovalStatus,
    DiscrepancyResolutionStatus,
    DisputeStatus,
    EntryType,
    LedgerAccountType,
    OutboxStatus,
    TransactionStatus,
    TransactionType,
    UserRole,
    WalletFrozenBy,
    WalletStatus,
)
from nexora.core.exceptions import (
    AuthorizationError,
    ConflictError,
    InsufficientFundsError,
    NotFoundError,
    RiskRejectedError,
    ValidationError,
)
from nexora.core.logging import request_id_ctx
from nexora.core.money import format_minor, validate_positive_minor
from nexora.core.pagination import decode_cursor, encode_cursor
from nexora.modules.admin.models import AdminApprovalRequest
from nexora.modules.admin.schemas import (
    AdminUpdateLimitsBody,
    AssignDiscrepancyBody,
    CreateAdminApprovalBody,
    CreateFeePolicyBody,
    DecideAdminApprovalBody,
    ResolveDiscrepancyBody,
    ResolveDisputeBody,
    ReverseTransactionBody,
    ReviewRiskBody,
    RollbackFeePolicyBody,
    ToggleKafkaOutageBody,
    UpdateMerchantStatusBody,
    UpdateUserKycBody,
    UpdateUserRoleBody,
    UpdateWalletStatusBody,
)
from nexora.modules.audit.models import AuditLog
from nexora.modules.audit.service import record_audit_log
from nexora.modules.auth.dependencies import AuthContext, require_roles
from nexora.modules.dispute.models import Dispute
from nexora.modules.fees.models import FeePolicy
from nexora.modules.fees.service import (
    create_fee_policy_version,
    rollback_fee_policy_version,
    serialize_fee_policy,
)
from nexora.modules.idempotency.service import purge_expired_idempotency_records
from nexora.modules.ledger.models import LedgerEntry, LedgerTransaction
from nexora.modules.ledger.service import (
    LedgerLeg,
    ensure_system_accounts,
    get_wallet_accounts,
    post_double_entry_transaction,
    transition_transaction_status,
)
from nexora.modules.merchant.models import Merchant
from nexora.modules.outbox.models import OutboxEvent, WorkerHeartbeat
from nexora.modules.outbox.worker import flush_outbox_batch, outbox_dispatcher
from nexora.modules.reconciliation.models import (
    ReconciliationCheckpoint,
    ReconciliationDiscrepancy,
    ReconciliationRun,
)
from nexora.modules.reconciliation.service import resolve_discrepancy, run_reconciliation
from nexora.modules.refund.models import Refund
from nexora.modules.refund.service import execute_refund
from nexora.modules.risk.models import RiskAssessment
from nexora.modules.transaction.router import build_transaction_detail
from nexora.modules.user.models import User
from nexora.modules.wallet.models import Wallet
from nexora.modules.wallet.service import serialize_wallet, update_wallet_limits, update_wallet_status

router = APIRouter(prefix="/admin", tags=["Admin Operations"])


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _require_admin_step_up(auth: AuthContext) -> None:
    if not auth.step_up_verified:
        raise RiskRejectedError(
            code="ADMIN_STEP_UP_REQUIRED",
            message="Step-up verification is required for privileged administrative actions.",
            decision="REQUIRE_STEP_UP_AUTH",
            reason_codes=["ADMIN_STEP_UP_REQUIRED"],
        )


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
        term = f"%{_escape_like(q.strip())}%"
        stmt = (
            select(User)
            .where(
                or_(
                    User.email.ilike(term, escape="\\"),
                    User.full_name.ilike(term, escape="\\"),
                    User.phone.ilike(term, escape="\\"),
                )
            )
            .order_by(User.created_at.desc())
            .limit(limit)
        )
    users = (await db.execute(stmt)).scalars().all()
    is_support_only = auth.role == UserRole.SUPPORT_AGENT
    items = []
    for u in users:
        w_res = await db.execute(select(Wallet).where(Wallet.user_id == u.id))
        wallet_rows = list(w_res.scalars().all())
        if is_support_only:
            local, _, dom = u.email.partition("@")
            masked_email = f"{local[:2]}***@{dom}" if local and dom else u.email
            masked_phone = f"***{u.phone[-4:]}" if u.phone and len(u.phone) >= 4 else "***"
            items.append(
                {
                    "id": str(u.id),
                    "email": masked_email,
                    "masked_email": masked_email,
                    "phone": masked_phone,
                    "full_name": u.full_name,
                    "role": u.role,
                    "status": u.status,
                    "kyc_tier": u.kyc_tier,
                    "email_verified": u.email_verified,
                    "phone_verified": u.phone_verified,
                    "created_at": u.created_at.isoformat(),
                    "wallets": [
                        {
                            "id": str(w.id),
                            "wallet_reference": w.wallet_reference,
                            "currency": w.currency,
                            "label": w.label,
                            "status": w.status,
                        }
                        for w in wallet_rows
                    ],
                }
            )
        else:
            wallets = [await serialize_wallet(db, w) for w in wallet_rows]
            items.append(
                {
                    "id": str(u.id),
                    "email": u.email,
                    "phone": u.phone,
                    "full_name": u.full_name,
                    "role": u.role,
                    "status": u.status,
                    "kyc_tier": u.kyc_tier,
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
    _require_admin_step_up(auth)
    target = await db.get(User, user_id)
    if target is None:
        raise NotFoundError("USER_NOT_FOUND", "User not found.")
    if target.id == auth.user.id:
        raise AuthorizationError("CANNOT_MODIFY_OWN_ROLE", "Administrators cannot elevate or change their own role.")
    privileged_admins = {UserRole.ADMIN.value, UserRole.SUPER_ADMIN.value}
    if (body.role.value in privileged_admins or target.role in privileged_admins) and auth.role != UserRole.SUPER_ADMIN:
        raise AuthorizationError(
            "SUPER_ADMIN_REQUIRED",
            "Only SUPER_ADMIN may grant or modify ADMIN and SUPER_ADMIN roles.",
        )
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


@router.post("/users/{user_id}/kyc")
async def admin_update_user_kyc(
    user_id: uuid.UUID,
    body: UpdateUserKycBody,
    auth: AuthContext = Depends(require_roles(UserRole.RISK_OFFICER, UserRole.ADMIN, UserRole.SUPER_ADMIN)),
    db: AsyncSession = Depends(get_db),
):
    _require_admin_step_up(auth)
    target = await db.get(User, user_id)
    if target is None:
        raise NotFoundError("USER_NOT_FOUND", "User not found.")
    prev = {"kyc_tier": target.kyc_tier}
    target.kyc_tier = body.kyc_tier.value
    await record_audit_log(
        db,
        actor_user_id=auth.user.id,
        actor_role=auth.user.role,
        action="USER_KYC_TIER_UPDATED",
        target_type="USER",
        target_id=str(target.id),
        reason=body.reason,
        previous_state=prev,
        new_state={"kyc_tier": target.kyc_tier},
        ip_address=auth.ip_address,
    )
    await db.commit()
    return {"user_id": str(target.id), "kyc_tier": target.kyc_tier}


@router.post("/wallets/{wallet_id}/status")
async def admin_update_wallet_status(
    wallet_id: uuid.UUID,
    body: UpdateWalletStatusBody,
    auth: AuthContext = Depends(require_roles(*PRIVILEGED_FINANCE_ROLES, UserRole.RISK_OFFICER)),
    db: AsyncSession = Depends(get_db),
):
    _require_admin_step_up(auth)
    if auth.role == UserRole.RISK_OFFICER and body.status == WalletStatus.ACTIVE:
        raise AuthorizationError(
            "PRIVILEGED_FINANCE_ROLE_REQUIRED",
            "RISK_OFFICER cannot directly reactivate locked wallets; submit a WALLET_UNFREEZE Maker-Checker request.",
        )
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
        frozen_by=WalletFrozenBy.ADMIN,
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
    _require_admin_step_up(auth)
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
    cursor: str | None = Query(default=None),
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
        term = f"%{_escape_like(q.strip())}%"
        stmt = stmt.where(
            or_(
                LedgerTransaction.reference.ilike(term, escape="\\"),
                LedgerTransaction.external_reference.ilike(term, escape="\\"),
                LedgerTransaction.description.ilike(term, escape="\\"),
            )
        )
    if cursor:
        cur_dt, cur_id = decode_cursor(cursor)
        stmt = stmt.where(
            or_(
                LedgerTransaction.created_at < cur_dt,
                and_(LedgerTransaction.created_at == cur_dt, LedgerTransaction.id < cur_id),
            )
        )
    rows = list(
        (
            await db.execute(
                stmt.order_by(LedgerTransaction.created_at.desc(), LedgerTransaction.id.desc()).limit(limit + 1)
            )
        )
        .scalars()
        .all()
    )
    has_more = len(rows) > limit
    page = rows[:limit]
    next_cursor = encode_cursor(page[-1].created_at, page[-1].id) if has_more and page else None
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
                "fee_minor": t.fee_minor,
                "refunded_amount_minor": t.refunded_amount_minor,
                "source_wallet_id": str(t.source_wallet_id) if t.source_wallet_id else None,
                "destination_wallet_id": str(t.destination_wallet_id) if t.destination_wallet_id else None,
                "external_reference": t.external_reference,
                "description": t.description,
                "created_at": t.created_at.isoformat(),
            }
            for t in page
        ],
        "next_cursor": next_cursor,
        "has_more": has_more,
    }


@router.get("/reports/transactions")
async def admin_export_transactions_report(
    format: str = Query(default="csv", pattern="^(csv|json)$"),
    status: str | None = Query(default=None),
    tx_type: str | None = Query(default=None),
    limit: int = Query(default=500, ge=1, le=2000),
    auth: AuthContext = Depends(require_roles(*PRIVILEGED_FINANCE_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(LedgerTransaction)
    if status:
        stmt = stmt.where(LedgerTransaction.status == status.upper())
    if tx_type:
        stmt = stmt.where(LedgerTransaction.tx_type == tx_type.upper())
    rows = list(
        (
            await db.execute(
                stmt.order_by(LedgerTransaction.created_at.desc(), LedgerTransaction.id.desc()).limit(limit)
            )
        )
        .scalars()
        .all()
    )
    if format == "json":
        return {
            "count": len(rows),
            "items": [
                {
                    "id": str(t.id),
                    "reference": t.reference,
                    "tx_type": t.tx_type,
                    "status": t.status,
                    "currency": t.currency,
                    "amount_minor": t.amount_minor,
                    "fee_minor": t.fee_minor,
                    "refunded_amount_minor": t.refunded_amount_minor,
                    "external_reference": t.external_reference,
                    "created_at": t.created_at.isoformat(),
                }
                for t in rows
            ],
        }
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "transaction_id",
            "reference",
            "tx_type",
            "status",
            "currency",
            "amount_minor",
            "fee_minor",
            "refunded_amount_minor",
            "external_reference",
            "created_at",
        ]
    )
    for t in rows:
        writer.writerow(
            [
                str(t.id),
                t.reference,
                t.tx_type,
                t.status,
                t.currency,
                t.amount_minor,
                t.fee_minor,
                t.refunded_amount_minor,
                t.external_reference or "",
                t.created_at.isoformat(),
            ]
        )
    return Response(
        content=buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="nexapay_transactions_report.csv"'},
    )


@router.get("/transactions/{transaction_id}")
async def admin_inspect_transaction(
    transaction_id: uuid.UUID,
    auth: AuthContext = Depends(require_roles(*ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    _require_admin_step_up(auth)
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
    _require_admin_step_up(auth)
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
    _require_admin_step_up(auth)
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


@router.post("/risk-assessments/{assessment_id}/review")
async def admin_review_risk_assessment(
    assessment_id: uuid.UUID,
    body: ReviewRiskBody,
    auth: AuthContext = Depends(require_roles(*PRIVILEGED_FINANCE_ROLES, UserRole.RISK_OFFICER)),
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
                "evidence_items": list(d.evidence_items or []),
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
    if tx is None:
        raise NotFoundError("TRANSACTION_NOT_FOUND", "Disputed transaction not found.")

    if body.resolution == DisputeStatus.RESOLVED_REFUNDED.value:
        if auth.role not in PRIVILEGED_FINANCE_ROLES:
            raise ValidationError("FINANCE_ROLE_REQUIRED", "Only finance/admin roles can authorize dispute refunds.")
        _require_admin_step_up(auth)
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
    _require_admin_step_up(auth)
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
    _require_admin_step_up(auth)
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
    severity: str | None = Query(default=None),
    auth: AuthContext = Depends(require_roles(*ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(ReconciliationDiscrepancy)
    if resolution_status:
        stmt = stmt.where(ReconciliationDiscrepancy.resolution_status == resolution_status.upper())
    if severity:
        stmt = stmt.where(ReconciliationDiscrepancy.severity == severity.upper())
    res = await db.execute(stmt.order_by(ReconciliationDiscrepancy.created_at.desc()).limit(100))
    return {
        "items": [
            {
                "id": str(d.id),
                "run_id": str(d.run_id),
                "provider_reference": d.provider_reference,
                "internal_transaction_id": str(d.internal_transaction_id) if d.internal_transaction_id else None,
                "discrepancy_type": d.discrepancy_type,
                "severity": d.severity,
                "assigned_to_user_id": str(d.assigned_to_user_id) if d.assigned_to_user_id else None,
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


@router.get("/reconciliation/checkpoints")
async def admin_list_reconciliation_checkpoints(
    auth: AuthContext = Depends(require_roles(*ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    res = await db.execute(select(ReconciliationCheckpoint).order_by(ReconciliationCheckpoint.updated_at.desc()))
    return {
        "items": [
            {
                "id": str(c.id),
                "provider_name": c.provider_name,
                "last_window_end": c.last_window_end.isoformat(),
                "last_provider_ref": c.last_provider_ref,
                "last_run_id": str(c.last_run_id) if c.last_run_id else None,
                "updated_at": c.updated_at.isoformat(),
            }
            for c in res.scalars().all()
        ]
    }


@router.patch("/reconciliation/discrepancies/{discrepancy_id}/assign")
async def admin_assign_discrepancy(
    discrepancy_id: uuid.UUID,
    body: AssignDiscrepancyBody,
    auth: AuthContext = Depends(require_roles(*PRIVILEGED_FINANCE_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    _require_admin_step_up(auth)
    disc = await db.get(ReconciliationDiscrepancy, discrepancy_id)
    if disc is None:
        raise NotFoundError("DISCREPANCY_NOT_FOUND", "Reconciliation discrepancy not found.")
    if body.assigned_to_user_id is not None:
        staff = await db.get(User, body.assigned_to_user_id)
        if staff is None:
            raise NotFoundError("USER_NOT_FOUND", "Assignee user not found.")
    prev = {
        "assigned_to_user_id": str(disc.assigned_to_user_id) if disc.assigned_to_user_id else None,
        "severity": disc.severity,
    }
    disc.assigned_to_user_id = body.assigned_to_user_id
    if body.severity is not None:
        disc.severity = body.severity
    await record_audit_log(
        db,
        actor_user_id=auth.user.id,
        actor_role=auth.role.value,
        action="RECONCILIATION_DISCREPANCY_ASSIGNED",
        target_type="RECONCILIATION_DISCREPANCY",
        target_id=str(disc.id),
        previous_state=prev,
        new_state={
            "assigned_to_user_id": str(disc.assigned_to_user_id) if disc.assigned_to_user_id else None,
            "severity": disc.severity,
        },
        ip_address=auth.ip_address,
    )
    await db.commit()
    return {
        "id": str(disc.id),
        "assigned_to_user_id": str(disc.assigned_to_user_id) if disc.assigned_to_user_id else None,
        "severity": disc.severity,
    }


@router.post("/reconciliation/discrepancies/{discrepancy_id}/resolve")
async def admin_resolve_discrepancy(
    discrepancy_id: uuid.UUID,
    body: ResolveDiscrepancyBody,
    auth: AuthContext = Depends(require_roles(*PRIVILEGED_FINANCE_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    _require_admin_step_up(auth)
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


@router.get("/outbox/poison")
async def admin_list_poison_outbox(
    limit: int = Query(default=100, ge=1, le=300),
    auth: AuthContext = Depends(require_roles(*ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    res = await db.execute(
        select(OutboxEvent)
        .where(OutboxEvent.status == OutboxStatus.POISON.value)
        .order_by(OutboxEvent.created_at.desc())
        .limit(limit)
    )
    return {
        "items": [
            {
                "id": str(ev.id),
                "aggregate_type": ev.aggregate_type,
                "aggregate_id": ev.aggregate_id,
                "event_type": ev.event_type,
                "event_version": ev.event_version,
                "topic": ev.topic,
                "retry_count": ev.retry_count,
                "last_error": ev.last_error,
                "payload": ev.payload,
                "created_at": ev.created_at.isoformat(),
            }
            for ev in res.scalars().all()
        ]
    }


@router.post("/outbox/flush")
async def admin_flush_outbox(auth: AuthContext = Depends(require_roles(*PRIVILEGED_FINANCE_ROLES))):
    _require_admin_step_up(auth)
    return await flush_outbox_batch(limit=100)


@router.post("/outbox/{event_id}/retry")
async def admin_retry_poison_outbox(
    event_id: uuid.UUID,
    auth: AuthContext = Depends(require_roles(*PRIVILEGED_FINANCE_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    _require_admin_step_up(auth)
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
    if get_settings().is_non_dev:
        raise AuthorizationError(
            "SIMULATOR_DISABLED_IN_PRODUCTION",
            "Outbox Kafka outage simulation is disabled in non-development environments.",
        )
    _require_admin_step_up(auth)
    outbox_dispatcher.simulate_kafka_outage = body.simulate_outage
    return {"simulate_kafka_outage": outbox_dispatcher.simulate_kafka_outage}


@router.get("/approvals")
async def admin_list_approvals(
    status: str | None = Query(default=None),
    auth: AuthContext = Depends(require_roles(*ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(AdminApprovalRequest)
    if status:
        stmt = stmt.where(AdminApprovalRequest.status == status.upper())
    res = await db.execute(stmt.order_by(AdminApprovalRequest.created_at.desc()).limit(100))
    return {
        "items": [
            {
                "id": str(r.id),
                "action": r.action,
                "target_type": r.target_type,
                "target_id": r.target_id,
                "payload": r.payload_json,
                "reason": r.reason,
                "requested_by_user_id": str(r.requested_by_user_id),
                "maker_user_id": str(r.requested_by_user_id),
                "approved_by_user_id": str(r.approved_by_user_id) if r.approved_by_user_id else None,
                "checker_user_id": str(r.approved_by_user_id) if r.approved_by_user_id else None,
                "status": r.status,
                "decision_note": r.decision_note,
                "requested_at": r.created_at.isoformat(),
                "created_at": r.created_at.isoformat(),
                "decided_at": r.decided_at.isoformat() if r.decided_at else None,
            }
            for r in res.scalars().all()
        ]
    }


@router.post("/approvals", status_code=201)
async def admin_create_approval_request(
    body: CreateAdminApprovalBody,
    auth: AuthContext = Depends(require_roles(*PRIVILEGED_FINANCE_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    """Maker submits a sensitive financial/role change request awaiting independent Checker approval."""
    _require_admin_step_up(auth)
    req = AdminApprovalRequest(
        action=body.action,
        target_type=body.target_type.upper(),
        target_id=body.target_id,
        payload_json=body.payload,
        reason=body.reason.strip(),
        requested_by_user_id=auth.user.id,
        status=AdminApprovalStatus.PENDING.value,
    )
    db.add(req)
    await db.flush()
    await record_audit_log(
        db,
        actor_user_id=auth.user.id,
        actor_role=auth.user.role,
        action="ADMIN_APPROVAL_REQUESTED",
        target_type="ADMIN_APPROVAL",
        target_id=str(req.id),
        reason=req.reason,
        new_state={"action": req.action, "target_id": req.target_id},
        ip_address=auth.ip_address,
    )
    await db.commit()
    return {"id": str(req.id), "action": req.action, "status": req.status}


@router.post("/approvals/{approval_id}/decide")
async def admin_decide_approval(
    approval_id: uuid.UUID,
    body: DecideAdminApprovalBody,
    auth: AuthContext = Depends(require_roles(UserRole.APPROVER, UserRole.ADMIN, UserRole.SUPER_ADMIN)),
    db: AsyncSession = Depends(get_db),
):
    """Checker approves or rejects a dual-control request created by a different admin."""
    _require_admin_step_up(auth)
    req = (
        await db.execute(select(AdminApprovalRequest).where(AdminApprovalRequest.id == approval_id).with_for_update())
    ).scalar_one_or_none()
    if req is None:
        raise NotFoundError("APPROVAL_NOT_FOUND", "Approval request not found.")
    if req.status != AdminApprovalStatus.PENDING.value:
        raise ConflictError("APPROVAL_ALREADY_DECIDED", f"Approval is already '{req.status}'.")
    if req.requested_by_user_id == auth.user.id:
        raise AuthorizationError("MAKER_CHECKER_SELF_APPROVAL_FORBIDDEN", "Maker cannot approve their own request.")

    now = datetime.now(UTC)
    req.approved_by_user_id = auth.user.id
    req.decision_note = body.note.strip()
    req.decided_at = now

    exec_result: dict | None = None
    if body.decision == "REJECT":
        req.status = AdminApprovalStatus.REJECTED.value
    else:
        if req.action in ("TRANSACTION_REVERSE", "HIGH_VALUE_REFUND"):
            tx = await db.get(LedgerTransaction, uuid.UUID(req.target_id))
            if tx is None:
                raise NotFoundError("TRANSACTION_NOT_FOUND", "Transaction not found.")
            remaining = tx.amount_minor - tx.refunded_amount_minor
            requested_amt = (
                int(req.payload_json["amount_minor"])
                if req.action == "HIGH_VALUE_REFUND" and req.payload_json.get("amount_minor") is not None
                else remaining
            )
            _, exec_result = await execute_refund(
                db,
                actor=auth.user,
                idempotency_key=f"maker-checker-{req.action.lower()}-{req.id}",
                original_transaction_id=tx.id,
                amount_minor=requested_amt,
                reason=f"{req.reason} (Dual-approved: {req.decision_note})",
                allow_approver_execution=True,
            )
        elif req.action == "WALLET_LIMITS_UPDATE":
            w = await db.get(Wallet, uuid.UUID(req.target_id))
            if w is None:
                raise NotFoundError("WALLET_NOT_FOUND", "Wallet not found.")
            p = req.payload_json
            await update_wallet_limits(
                db,
                wallet=w,
                per_transaction_limit_minor=int(p["per_transaction_limit_minor"]),
                daily_limit_minor=int(p["daily_limit_minor"]),
                monthly_limit_minor=int(p["monthly_limit_minor"]),
                require_step_up_above_minor=int(p.get("require_step_up_above_minor", 5_000_000)),
                actor_user_id=auth.user.id,
                actor_role=auth.user.role,
            )
            exec_result = {"wallet_id": str(w.id), "limits_updated": True}
        elif req.action == "ROLE_CHANGE":
            if auth.role != UserRole.SUPER_ADMIN:
                raise AuthorizationError("SUPER_ADMIN_REQUIRED", "Only SUPER_ADMIN may approve role elevation.")
            target = await db.get(User, uuid.UUID(req.target_id))
            if target is None:
                raise NotFoundError("USER_NOT_FOUND", "User not found.")
            new_role = UserRole(str(req.payload_json["role"]))
            target.role = new_role.value
            exec_result = {"user_id": str(target.id), "role": target.role}
        elif req.action == "WALLET_UNFREEZE":
            w = await db.get(Wallet, uuid.UUID(req.target_id))
            if w is None:
                raise NotFoundError("WALLET_NOT_FOUND", "Wallet not found.")
            await update_wallet_status(
                db,
                wallet=w,
                new_status=WalletStatus.ACTIVE,
                reason=f"{req.reason} (Dual-approved: {req.decision_note})",
                actor_user_id=auth.user.id,
                actor_role=auth.user.role,
                frozen_by=WalletFrozenBy.ADMIN,
            )
            exec_result = {"wallet_id": str(w.id), "status": w.status}
        elif req.action == "MANUAL_ADJUSTMENT":
            w = await db.get(Wallet, uuid.UUID(req.target_id))
            if w is None:
                raise NotFoundError("WALLET_NOT_FOUND", "Wallet not found.")
            p = req.payload_json
            direction = str(p.get("direction", "CREDIT")).upper()
            if direction not in ("CREDIT", "DEBIT"):
                raise ValidationError("INVALID_ADJUSTMENT_DIRECTION", "direction must be CREDIT or DEBIT.")
            adj_minor = validate_positive_minor(int(p["amount_minor"]))
            currency = str(p.get("currency", w.currency)).upper()
            if currency != w.currency:
                raise ValidationError("CURRENCY_MISMATCH", f"Adjustment currency {currency} != wallet {w.currency}.")
            sys_accts = await ensure_system_accounts(db, currency, shard_key=w.id)
            sys_adj = sys_accts[LedgerAccountType.SYSTEM_ADJUSTMENT]
            w_avail, _ = await get_wallet_accounts(db, w.id)
            if direction == "CREDIT":
                legs = [
                    LedgerLeg(account_id=sys_adj.id, entry_type=EntryType.DEBIT, amount_minor=adj_minor, description=f"Manual credit adjustment: {req.reason}"),
                    LedgerLeg(account_id=w_avail.id, entry_type=EntryType.CREDIT, amount_minor=adj_minor, description=f"Manual credit adjustment: {req.reason}"),
                ]
                src_wid, dst_wid = None, w.id
            else:
                legs = [
                    LedgerLeg(account_id=w_avail.id, entry_type=EntryType.DEBIT, amount_minor=adj_minor, description=f"Manual debit adjustment: {req.reason}"),
                    LedgerLeg(account_id=sys_adj.id, entry_type=EntryType.CREDIT, amount_minor=adj_minor, description=f"Manual debit adjustment: {req.reason}"),
                ]
                src_wid, dst_wid = w.id, None
            adj_tx = await post_double_entry_transaction(
                db,
                tx_type=TransactionType.ADJUSTMENT,
                status=TransactionStatus.SUCCEEDED,
                currency=currency,
                amount_minor=adj_minor,
                fee_minor=0,
                legs=legs,
                initiator_user_id=auth.user.id,
                source_wallet_id=src_wid,
                destination_wallet_id=dst_wid,
                category="TRANSFERS",
                description=f"Dual-approved adjustment ({direction}): {req.reason}",
                metadata={"approval_id": str(req.id), "direction": direction},
                actor_id=auth.user.id,
                transition_reason=f"Dual-approved by {auth.user.email}: {req.decision_note}",
            )
            exec_result = {"transaction_id": str(adj_tx.id), "reference": adj_tx.reference, "direction": direction, "amount_minor": adj_minor}
        elif req.action == "FEE_POLICY_UPDATE":
            p = req.payload_json
            pol = await create_fee_policy_version(
                db,
                operation_type=str(p["operation_type"]),
                currency=str(p.get("currency", "INR")),
                flat_fee_minor=int(p.get("flat_fee_minor", 0)),
                fee_bps=int(p.get("fee_bps", 0)),
                min_fee_minor=int(p.get("min_fee_minor", 0)),
                max_fee_minor=int(p["max_fee_minor"]) if p.get("max_fee_minor") is not None else None,
                description=f"{req.reason} (Dual-approved: {req.decision_note})",
                actor_user_id=auth.user.id,
                actor_role=auth.user.role,
            )
            exec_result = serialize_fee_policy(pol)
        elif req.action == "CONFIG_ROLLBACK":
            p = req.payload_json
            pol = await rollback_fee_policy_version(
                db,
                operation_type=str(p["operation_type"]),
                currency=str(p.get("currency", "INR")),
                target_version=int(p["target_version"]),
                reason=f"{req.reason} (Dual-approved: {req.decision_note})",
                actor_user_id=auth.user.id,
                actor_role=auth.user.role,
            )
            exec_result = serialize_fee_policy(pol)
        elif req.action == "PROVIDER_SECRET_ROTATE":
            if auth.role not in (UserRole.ADMIN, UserRole.SUPER_ADMIN, UserRole.APPROVER):
                raise AuthorizationError("CHECKER_ROLE_REQUIRED", "Authorized Checker required for webhook secret rotation.")
            settings = get_settings()
            candidate = req.payload_json.get("new_secret")
            if candidate is not None:
                new_secret = str(candidate).strip()
                if len(new_secret) < 32:
                    raise ValidationError("WEAK_WEBHOOK_SECRET", "Rotated provider webhook secret must be at least 32 characters.")
            else:
                new_secret = secrets.token_urlsafe(40)
            prev_secret = settings.provider_webhook_secret
            prev_fp = hashlib.sha256(prev_secret.encode("utf-8")).hexdigest()[:12]
            new_fp = hashlib.sha256(new_secret.encode("utf-8")).hexdigest()[:12]
            settings.provider_webhook_previous_secret = prev_secret
            settings.provider_webhook_secret = new_secret
            exec_result = {
                "rotated": True,
                "previous_key_fingerprint": prev_fp,
                "new_key_fingerprint": new_fp,
                "dual_window_active": True,
            }
        req.status = AdminApprovalStatus.EXECUTED.value

    corr_id = request_id_ctx.get("-")
    await record_audit_log(
        db,
        actor_user_id=auth.user.id,
        actor_role=auth.user.role,
        action=f"ADMIN_APPROVAL_{req.status}",
        target_type="ADMIN_APPROVAL",
        target_id=str(req.id),
        reason=req.decision_note,
        previous_state={"status": AdminApprovalStatus.PENDING.value},
        new_state={
            "approval_id": str(req.id),
            "action": req.action,
            "status": req.status,
            "maker_user_id": str(req.requested_by_user_id),
            "checker_user_id": str(auth.user.id),
            "requested_at": req.created_at.isoformat(),
            "decided_at": now.isoformat(),
            "maker_reason": req.reason,
            "decision_note": req.decision_note,
            "correlation_id": corr_id,
            "execution_result": exec_result,
        },
        ip_address=auth.ip_address,
    )
    await db.commit()
    return {
        "id": str(req.id),
        "status": req.status,
        "maker_user_id": str(req.requested_by_user_id),
        "checker_user_id": str(auth.user.id),
        "requested_at": req.created_at.isoformat(),
        "decided_at": now.isoformat(),
        "correlation_id": corr_id,
        "result": exec_result,
    }


@router.get("/fee-policies")
async def admin_list_fee_policies(
    operation_type: str | None = Query(default=None),
    currency: str | None = Query(default=None),
    auth: AuthContext = Depends(require_roles(*ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(FeePolicy)
    if operation_type:
        stmt = stmt.where(FeePolicy.operation_type == operation_type.strip().upper())
    if currency:
        stmt = stmt.where(FeePolicy.currency == currency.strip().upper())
    rows = list(
        (
            await db.execute(
                stmt.order_by(FeePolicy.operation_type.asc(), FeePolicy.currency.asc(), FeePolicy.policy_version.desc())
            )
        )
        .scalars()
        .all()
    )
    return {"items": [serialize_fee_policy(p) for p in rows]}


@router.post("/fee-policies", status_code=201)
async def admin_create_fee_policy(
    body: CreateFeePolicyBody,
    auth: AuthContext = Depends(require_roles(*PRIVILEGED_FINANCE_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    _require_admin_step_up(auth)
    pol = await create_fee_policy_version(
        db,
        operation_type=body.operation_type,
        currency=body.currency,
        flat_fee_minor=body.flat_fee_minor,
        fee_bps=body.fee_bps,
        min_fee_minor=body.min_fee_minor,
        max_fee_minor=body.max_fee_minor,
        description=body.description,
        actor_user_id=auth.user.id,
        actor_role=auth.role.value,
    )
    await db.commit()
    return serialize_fee_policy(pol)


@router.post("/fee-policies/rollback")
async def admin_rollback_fee_policy(
    body: RollbackFeePolicyBody,
    auth: AuthContext = Depends(require_roles(*PRIVILEGED_FINANCE_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    _require_admin_step_up(auth)
    pol = await rollback_fee_policy_version(
        db,
        operation_type=body.operation_type,
        currency=body.currency,
        target_version=body.target_version,
        reason=body.reason,
        actor_user_id=auth.user.id,
        actor_role=auth.role.value,
    )
    await db.commit()
    return serialize_fee_policy(pol)


@router.get("/workers")
async def admin_list_workers(
    auth: AuthContext = Depends(require_roles(*ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    now = datetime.now(UTC)
    rows = list((await db.execute(select(WorkerHeartbeat).order_by(WorkerHeartbeat.worker_name.asc()))).scalars().all())
    return {
        "items": [
            {
                "worker_name": w.worker_name,
                "status": w.status,
                "is_stale": (now - w.last_heartbeat_at).total_seconds() > 120,
                "last_heartbeat_at": w.last_heartbeat_at.isoformat(),
                "last_success_at": w.last_success_at.isoformat() if w.last_success_at else None,
                "last_error": w.last_error,
                "processed_count": w.processed_count,
                "queue_depth": w.queue_depth,
                "metadata": w.metadata_json,
            }
            for w in rows
        ]
    }


@router.get("/audit-logs")
async def admin_list_audit_logs(
    action: str | None = Query(default=None),
    cursor: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=300),
    auth: AuthContext = Depends(require_roles(*ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(AuditLog)
    if action:
        stmt = stmt.where(AuditLog.action == action.strip().upper())
    if cursor:
        cur_dt, cur_id = decode_cursor(cursor)
        stmt = stmt.where(
            or_(
                AuditLog.created_at < cur_dt,
                and_(AuditLog.created_at == cur_dt, AuditLog.id < cur_id),
            )
        )
    rows = list(
        (await db.execute(stmt.order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(limit + 1)))
        .scalars()
        .all()
    )
    has_more = len(rows) > limit
    page = rows[:limit]
    next_cursor = encode_cursor(page[-1].created_at, page[-1].id) if has_more and page else None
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
            for a in page
        ],
        "next_cursor": next_cursor,
        "has_more": has_more,
    }
