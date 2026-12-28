import csv
import io
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.database import get_db
from nexora.core.enums import ADMIN_ROLES
from nexora.core.exceptions import AuthorizationError, NotFoundError
from nexora.core.money import format_minor
from nexora.core.pagination import decode_cursor, encode_cursor
from nexora.modules.account.models import LedgerAccount
from nexora.modules.auth.dependencies import AuthContext, get_current_auth
from nexora.modules.dispute.models import Dispute
from nexora.modules.ledger.models import LedgerEntry, LedgerPostingBatch, LedgerTransaction
from nexora.modules.refund.models import Refund
from nexora.modules.transaction.models import TransactionStateHistory
from nexora.modules.wallet.models import Wallet

tx_router = APIRouter(prefix="/transactions", tags=["Transactions & Receipts"])
statements_router = APIRouter(prefix="/statements", tags=["Statements"])


def _serialize_tx_summary(tx: LedgerTransaction, my_wallet_ids: set[uuid.UUID]) -> dict:
    direction = "NEUTRAL"
    if tx.source_wallet_id in my_wallet_ids and tx.destination_wallet_id not in my_wallet_ids:
        direction = "OUTGOING"
    elif tx.destination_wallet_id in my_wallet_ids and tx.source_wallet_id not in my_wallet_ids:
        direction = "INCOMING"

    return {
        "id": str(tx.id),
        "reference": tx.reference,
        "tx_type": tx.tx_type,
        "status": tx.status,
        "direction": direction,
        "currency": tx.currency,
        "amount_minor": tx.amount_minor,
        "amount_formatted": format_minor(tx.amount_minor, tx.currency),
        "fee_minor": tx.fee_minor,
        "fee_formatted": format_minor(tx.fee_minor, tx.currency),
        "refunded_amount_minor": tx.refunded_amount_minor,
        "refunded_amount_formatted": format_minor(tx.refunded_amount_minor, tx.currency),
        "source_wallet_id": str(tx.source_wallet_id) if tx.source_wallet_id else None,
        "destination_wallet_id": str(tx.destination_wallet_id) if tx.destination_wallet_id else None,
        "related_transaction_id": str(tx.related_transaction_id) if tx.related_transaction_id else None,
        "external_reference": tx.external_reference,
        "category": tx.category,
        "description": tx.description,
        "metadata": tx.metadata_json,
        "created_at": tx.created_at.isoformat(),
        "completed_at": tx.completed_at.isoformat() if tx.completed_at else None,
    }


async def build_transaction_detail(
    db: AsyncSession, *, tx: LedgerTransaction, my_wallet_ids: set[uuid.UUID]
) -> dict:
    entries_res = await db.execute(
        select(LedgerEntry, LedgerAccount)
        .join(LedgerAccount, LedgerAccount.id == LedgerEntry.account_id)
        .where(LedgerEntry.transaction_id == tx.id)
        .order_by(LedgerEntry.created_at.asc(), LedgerEntry.entry_type.desc())
    )
    ledger_entries = []
    total_debits = 0
    total_credits = 0
    for entry, acct in entries_res.all():
        if entry.entry_type == "DEBIT":
            total_debits += entry.amount_minor
        else:
            total_credits += entry.amount_minor
        ledger_entries.append(
            {
                "id": str(entry.id),
                "account_id": str(entry.account_id),
                "account_code": acct.account_code,
                "account_type": acct.account_type,
                "accounting_category": acct.accounting_category,
                "normal_balance": acct.normal_balance,
                "is_system_account": acct.is_system,
                "entry_type": entry.entry_type,
                "amount_minor": entry.amount_minor,
                "amount_formatted": format_minor(entry.amount_minor, entry.currency),
                "balance_after_minor": entry.balance_after_minor,
                "balance_after_formatted": format_minor(entry.balance_after_minor, entry.currency),
                "description": entry.description,
                "created_at": entry.created_at.isoformat(),
            }
        )

    hist_res = await db.execute(
        select(TransactionStateHistory)
        .where(TransactionStateHistory.transaction_id == tx.id)
        .order_by(TransactionStateHistory.created_at.asc())
    )
    state_history = [
        {
            "id": str(h.id),
            "from_status": h.from_status,
            "to_status": h.to_status,
            "reason": h.reason,
            "actor_id": str(h.actor_id) if h.actor_id else None,
            "created_at": h.created_at.isoformat(),
        }
        for h in hist_res.scalars().all()
    ]

    ref_res = await db.execute(select(Refund).where(Refund.original_transaction_id == tx.id))
    refunds = [
        {
            "id": str(r.id),
            "reference": r.reference,
            "amount_minor": r.amount_minor,
            "amount_formatted": format_minor(r.amount_minor, r.currency),
            "reason": r.reason,
            "status": r.status,
            "created_at": r.created_at.isoformat(),
        }
        for r in ref_res.scalars().all()
    ]

    dsp_res = await db.execute(select(Dispute).where(Dispute.transaction_id == tx.id))
    disputes = [
        {
            "id": str(d.id),
            "reference": d.reference,
            "reason_code": d.reason_code,
            "status": d.status,
            "evidence_items": list(d.evidence_items or []),
            "created_at": d.created_at.isoformat(),
        }
        for d in dsp_res.scalars().all()
    ]

    batches_res = await db.execute(
        select(LedgerPostingBatch)
        .where(LedgerPostingBatch.transaction_id == tx.id)
        .order_by(LedgerPostingBatch.batch_sequence.asc())
    )
    posting_batches = [
        {
            "id": str(b.id),
            "posting_phase": b.posting_phase,
            "batch_sequence": b.batch_sequence,
            "principal_minor": b.principal_minor,
            "fee_minor": b.fee_minor,
            "currency": b.currency,
            "operation_reference": b.operation_reference,
            "status": b.status,
            "created_at": b.created_at.isoformat(),
        }
        for b in batches_res.scalars().all()
    ]

    related_tx_ref = None
    if tx.related_transaction_id is not None:
        rel_tx = await db.get(LedgerTransaction, tx.related_transaction_id)
        if rel_tx is not None:
            related_tx_ref = rel_tx.reference

    detail = _serialize_tx_summary(tx, my_wallet_ids)
    detail["ledger_entries"] = ledger_entries
    detail["posting_batches"] = posting_batches
    detail["related_transaction_reference"] = related_tx_ref
    detail["ledger_balance_proof"] = {
        "total_debits_minor": total_debits,
        "total_credits_minor": total_credits,
        "is_balanced": total_debits == total_credits,
    }
    detail["state_history"] = state_history
    detail["refunds"] = refunds
    detail["disputes"] = disputes
    return detail


@tx_router.get("")
async def list_transactions(
    wallet_id: uuid.UUID | None = Query(default=None),
    tx_type: str | None = Query(default=None),
    status: str | None = Query(default=None),
    q: str | None = Query(default=None),
    cursor: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    w_res = await db.execute(select(Wallet.id).where(Wallet.user_id == auth.user.id))
    my_wallet_ids = set(w_res.scalars().all())

    if wallet_id is not None:
        if wallet_id not in my_wallet_ids and auth.role not in ADMIN_ROLES:
            raise AuthorizationError("FORBIDDEN", "Cannot view transactions for another user's wallet.")
        scope_cond = or_(
            LedgerTransaction.source_wallet_id == wallet_id,
            LedgerTransaction.destination_wallet_id == wallet_id,
        )
    else:
        if not my_wallet_ids:
            return {"items": [], "limit": limit, "offset": offset, "next_cursor": None, "has_more": False}
        scope_cond = or_(
            LedgerTransaction.initiator_user_id == auth.user.id,
            LedgerTransaction.source_wallet_id.in_(my_wallet_ids),
            LedgerTransaction.destination_wallet_id.in_(my_wallet_ids),
        )

    filters = [scope_cond]
    if tx_type:
        filters.append(LedgerTransaction.tx_type == tx_type.upper())
    if status:
        filters.append(LedgerTransaction.status == status.upper())
    if q:
        term = f"%{q.strip()}%"
        filters.append(
            or_(
                LedgerTransaction.reference.ilike(term),
                LedgerTransaction.description.ilike(term),
                LedgerTransaction.external_reference.ilike(term),
            )
        )
    if cursor:
        cur_dt, cur_id = decode_cursor(cursor)
        filters.append(
            or_(
                LedgerTransaction.created_at < cur_dt,
                and_(LedgerTransaction.created_at == cur_dt, LedgerTransaction.id < cur_id),
            )
        )

    stmt = (
        select(LedgerTransaction)
        .where(and_(*filters))
        .order_by(LedgerTransaction.created_at.desc(), LedgerTransaction.id.desc())
        .limit(limit + 1)
    )
    if not cursor and offset > 0:
        stmt = stmt.offset(offset)

    rows = list((await db.execute(stmt)).scalars().all())
    has_more = len(rows) > limit
    page = rows[:limit]
    next_cursor = encode_cursor(page[-1].created_at, page[-1].id) if has_more and page else None
    return {
        "items": [_serialize_tx_summary(t, my_wallet_ids) for t in page],
        "limit": limit,
        "offset": offset,
        "next_cursor": next_cursor,
        "has_more": has_more,
    }


@tx_router.get("/{transaction_id}")
async def get_transaction_detail(
    transaction_id: uuid.UUID,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    tx = await db.get(LedgerTransaction, transaction_id)
    if tx is None:
        raise NotFoundError("TRANSACTION_NOT_FOUND", "Transaction not found.")

    w_res = await db.execute(select(Wallet.id).where(Wallet.user_id == auth.user.id))
    my_wallet_ids = set(w_res.scalars().all())
    if (
        auth.role not in ADMIN_ROLES
        and tx.initiator_user_id != auth.user.id
        and tx.source_wallet_id not in my_wallet_ids
        and tx.destination_wallet_id not in my_wallet_ids
    ):
        raise AuthorizationError("FORBIDDEN", "You do not have access to this transaction.")

    return await build_transaction_detail(db, tx=tx, my_wallet_ids=my_wallet_ids)


@tx_router.post("/{transaction_id}/sync-status")
async def sync_transaction_status(
    transaction_id: uuid.UUID,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    """Safely check due delayed settlement jobs and return fresh status without releasing holds prematurely."""
    from nexora.modules.provider_sim.jobs import process_due_scheduled_jobs
    from nexora.modules.provider_sim.service import get_provider_adapter

    tx = await db.get(LedgerTransaction, transaction_id)
    if tx is None:
        raise NotFoundError("TRANSACTION_NOT_FOUND", "Transaction not found.")

    w_res = await db.execute(select(Wallet.id).where(Wallet.user_id == auth.user.id))
    my_wallet_ids = set(w_res.scalars().all())
    if (
        auth.role not in ADMIN_ROLES
        and tx.initiator_user_id != auth.user.id
        and tx.source_wallet_id not in my_wallet_ids
        and tx.destination_wallet_id not in my_wallet_ids
    ):
        raise AuthorizationError("FORBIDDEN", "You do not have access to this transaction.")

    await process_due_scheduled_jobs(limit=10)
    await db.refresh(tx)
    provider_snapshot = None
    if tx.external_reference:
        provider_snapshot = await get_provider_adapter().fetch_status(db, provider_reference=tx.external_reference)

    detail = await build_transaction_detail(db, tx=tx, my_wallet_ids=my_wallet_ids)
    detail["provider_status"] = provider_snapshot.status if provider_snapshot else None
    return detail


@tx_router.get("/{transaction_id}/receipt")
async def download_transaction_receipt(
    transaction_id: uuid.UUID,
    format: str = Query(default="pdf", pattern="^(pdf|json)$"),
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    detail = await get_transaction_detail(transaction_id=transaction_id, auth=auth, db=db)
    if format == "json":
        return detail

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    width, height = A4
    y = height - 50
    c.setFont("Helvetica-Bold", 18)
    c.drawString(50, y, "NEXAPAY — OFFICIAL TRANSACTION RECEIPT")
    y -= 28
    c.setFont("Helvetica", 10)
    lines = [
        f"Reference: {detail['reference']}",
        f"Transaction ID: {detail['id']}",
        f"Type: {detail['tx_type']}   |   Status: {detail['status']}",
        f"Amount: {detail['amount_formatted']} ({detail['currency']})",
        f"External Reference: {detail['external_reference'] or 'N/A'}",
        f"Description: {detail['description'] or 'N/A'}",
        f"Created At: {detail['created_at']}",
        f"Completed At: {detail['completed_at'] or 'Pending'}",
        "-" * 85,
        f"Double-Entry Proof: Balanced={detail['ledger_balance_proof']['is_balanced']} "
        f"(Debits={detail['ledger_balance_proof']['total_debits_minor']} minor, "
        f"Credits={detail['ledger_balance_proof']['total_credits_minor']} minor)",
    ]
    for line in lines:
        c.drawString(50, y, line)
        y -= 18

    y -= 8
    c.setFont("Helvetica-Bold", 11)
    c.drawString(50, y, "Posted Double-Entry Ledger Legs:")
    y -= 18
    c.setFont("Helvetica", 9)
    for leg in detail["ledger_entries"]:
        c.drawString(
            55,
            y,
            f"{leg['entry_type']:6s} | {leg['account_code'][:36]:36s} | {leg['amount_formatted']} | After: {leg['balance_after_formatted']}",
        )
        y -= 15
        if y < 60:
            c.showPage()
            y = height - 50

    c.save()
    pdf_bytes = buf.getvalue()
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="receipt-{detail["reference"]}.pdf"'},
    )


@statements_router.get("")
async def generate_statement(
    wallet_id: uuid.UUID | None = Query(default=None),
    format: str = Query(default="json", pattern="^(json|csv|pdf)$"),
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    w_stmt = select(Wallet).where(Wallet.user_id == auth.user.id)
    if wallet_id:
        w_stmt = w_stmt.where(Wallet.id == wallet_id)
    w_res = await db.execute(w_stmt.order_by(Wallet.is_default.desc()))
    wallet = w_res.scalars().first()
    if wallet is None:
        raise NotFoundError("WALLET_NOT_FOUND", "Wallet not found for statement.")

    acct_res = await db.execute(
        select(LedgerAccount).where(
            LedgerAccount.wallet_id == wallet.id,
            LedgerAccount.account_type == "WALLET_AVAILABLE",
        )
    )
    avail_acct = acct_res.scalar_one()

    entries_res = await db.execute(
        select(LedgerEntry, LedgerTransaction)
        .join(LedgerTransaction, LedgerTransaction.id == LedgerEntry.transaction_id)
        .where(LedgerEntry.account_id == avail_acct.id)
        .order_by(LedgerEntry.created_at.asc())
        .limit(500)
    )
    rows: list[dict[str, Any]] = []
    for entry, tx in entries_res.all():
        rows.append(
            {
                "date": entry.created_at.isoformat(),
                "reference": tx.reference,
                "tx_type": tx.tx_type,
                "entry_type": entry.entry_type,
                "amount_minor": entry.amount_minor,
                "amount_formatted": format_minor(entry.amount_minor, entry.currency),
                "balance_after_minor": entry.balance_after_minor,
                "balance_after_formatted": format_minor(entry.balance_after_minor, entry.currency),
                "description": entry.description or tx.description or "",
            }
        )

    if format == "json":
        return {
            "wallet_id": str(wallet.id),
            "wallet_reference": wallet.wallet_reference,
            "currency": wallet.currency,
            "generated_at": datetime.now(UTC).isoformat(),
            "entries": rows,
        }

    if format == "csv":
        out = io.StringIO()
        writer = csv.DictWriter(
            out,
            fieldnames=[
                "date",
                "reference",
                "tx_type",
                "entry_type",
                "amount_minor",
                "amount_formatted",
                "balance_after_minor",
                "balance_after_formatted",
                "description",
            ],
        )
        writer.writeheader()
        writer.writerows(rows)
        return Response(
            content=out.getvalue(),
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="statement-{wallet.wallet_reference}.csv"'},
        )

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    width, height = A4
    y = height - 50
    c.setFont("Helvetica-Bold", 15)
    c.drawString(45, y, f"NEXAPAY STATEMENT — {wallet.wallet_reference} ({wallet.currency})")
    y -= 22
    c.setFont("Helvetica", 9)
    c.drawString(45, y, f"Account Holder: {auth.user.full_name} ({auth.user.email})")
    y -= 20
    for r in rows:
        line = f"{r['date'][:19]} | {r['reference']} | {r['entry_type']:6s} | {r['amount_formatted']} | Bal: {r['balance_after_formatted']} | {r['description'][:30]}"
        c.drawString(45, y, line)
        y -= 14
        if y < 50:
            c.showPage()
            y = height - 50
    c.save()
    return Response(
        content=buf.getvalue(),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="statement-{wallet.wallet_reference}.pdf"'},
    )
