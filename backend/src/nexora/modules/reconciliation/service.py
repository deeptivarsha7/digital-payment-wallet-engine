import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.enums import (
    DiscrepancyResolutionStatus,
    DiscrepancyType,
    EntryType,
    NormalBalance,
    TransactionStatus,
    TransactionType,
)
from nexora.core.exceptions import ConflictError, NotFoundError, ValidationError
from nexora.core.metrics import RECON_OPEN_DISCREPANCIES
from nexora.core.money import format_minor
from nexora.modules.account.models import LedgerAccount, WalletBalance
from nexora.modules.audit.service import record_audit_log
from nexora.modules.ledger.models import LedgerEntry, LedgerTransaction
from nexora.modules.provider_sim.models import ProviderTransaction
from nexora.modules.provider_sim.service import _handle_funding_webhook, _handle_withdrawal_webhook
from nexora.modules.reconciliation.models import ReconciliationDiscrepancy, ReconciliationRun


async def run_reconciliation(
    session: AsyncSession,
    *,
    triggered_by_user_id: uuid.UUID | None,
) -> dict[str, Any]:
    """Compare external provider records against internal ledger transactions and detect discrepancies."""
    run = ReconciliationRun(
        triggered_by_user_id=triggered_by_user_id,
        status="RUNNING",
    )
    session.add(run)
    await session.flush()

    provider_rows = (
        await session.execute(select(ProviderTransaction).order_by(ProviderTransaction.created_at.asc()))
    ).scalars().all()

    internal_rows = (
        await session.execute(
            select(LedgerTransaction).where(
                LedgerTransaction.tx_type.in_(
                    [TransactionType.FUNDING.value, TransactionType.WITHDRAWAL.value]
                ),
                LedgerTransaction.external_reference.is_not(None),
            )
        )
    ).scalars().all()

    internal_by_ref = {tx.external_reference: tx for tx in internal_rows if tx.external_reference}
    provider_by_ref = {ptx.provider_reference: ptx for ptx in provider_rows}

    total_checked = 0
    matched = 0
    unmatched = 0
    amount_mismatch = 0
    status_mismatch = 0
    discrepancies: list[ReconciliationDiscrepancy] = []

    for ptx in provider_rows:
        total_checked += 1
        itx = internal_by_ref.get(ptx.provider_reference)
        if itx is None:
            unmatched += 1
            discrepancies.append(
                ReconciliationDiscrepancy(
                    run_id=run.id,
                    provider_reference=ptx.provider_reference,
                    internal_transaction_id=None,
                    discrepancy_type=DiscrepancyType.MISSING_INTERNAL.value,
                    provider_status=ptx.status,
                    internal_status=None,
                    provider_amount_minor=ptx.amount_minor,
                    internal_amount_minor=None,
                    currency=ptx.currency,
                )
            )
            continue

        if ptx.amount_minor != itx.amount_minor or ptx.currency != itx.currency:
            amount_mismatch += 1
            discrepancies.append(
                ReconciliationDiscrepancy(
                    run_id=run.id,
                    provider_reference=ptx.provider_reference,
                    internal_transaction_id=itx.id,
                    discrepancy_type=DiscrepancyType.AMOUNT_MISMATCH.value,
                    provider_status=ptx.status,
                    internal_status=itx.status,
                    provider_amount_minor=ptx.amount_minor,
                    internal_amount_minor=itx.amount_minor,
                    currency=ptx.currency,
                )
            )
            continue

        is_status_aligned = (
            (ptx.status == "SUCCEEDED" and itx.status == TransactionStatus.SUCCEEDED.value)
            or (ptx.status == "FAILED" and itx.status == TransactionStatus.FAILED.value)
            or (
                ptx.status == "PENDING"
                and itx.status
                in (
                    TransactionStatus.PENDING.value,
                    TransactionStatus.PROCESSING.value,
                    TransactionStatus.UNKNOWN.value,
                )
            )
        )
        if not is_status_aligned:
            status_mismatch += 1
            discrepancies.append(
                ReconciliationDiscrepancy(
                    run_id=run.id,
                    provider_reference=ptx.provider_reference,
                    internal_transaction_id=itx.id,
                    discrepancy_type=DiscrepancyType.STATUS_MISMATCH.value,
                    provider_status=ptx.status,
                    internal_status=itx.status,
                    provider_amount_minor=ptx.amount_minor,
                    internal_amount_minor=itx.amount_minor,
                    currency=ptx.currency,
                )
            )
            continue

        matched += 1

    for ref, itx in internal_by_ref.items():
        if ref not in provider_by_ref:
            total_checked += 1
            unmatched += 1
            discrepancies.append(
                ReconciliationDiscrepancy(
                    run_id=run.id,
                    provider_reference=ref,
                    internal_transaction_id=itx.id,
                    discrepancy_type=DiscrepancyType.MISSING_PROVIDER.value,
                    provider_status=None,
                    internal_status=itx.status,
                    provider_amount_minor=None,
                    internal_amount_minor=itx.amount_minor,
                    currency=itx.currency,
                )
            )

    for d in discrepancies:
        # Avoid re-opening identical discrepancy if already OPEN for the same provider_reference & type
        existing_open = await session.execute(
            select(ReconciliationDiscrepancy).where(
                ReconciliationDiscrepancy.provider_reference == d.provider_reference,
                ReconciliationDiscrepancy.discrepancy_type == d.discrepancy_type,
                ReconciliationDiscrepancy.resolution_status == DiscrepancyResolutionStatus.OPEN.value,
            )
        )
        if existing_open.scalar_one_or_none() is None:
            session.add(d)

    # Internal accounting integrity checks: per-currency sums, unbalanced transactions,
    # balance projection vs ledger recomputation, and negative user balance guard.
    currency_rows = (
        await session.execute(
            select(
                LedgerEntry.currency,
                func.coalesce(
                    func.sum(case((LedgerEntry.entry_type == EntryType.DEBIT.value, LedgerEntry.amount_minor), else_=0)),
                    0,
                ),
                func.coalesce(
                    func.sum(case((LedgerEntry.entry_type == EntryType.CREDIT.value, LedgerEntry.amount_minor), else_=0)),
                    0,
                ),
            ).group_by(LedgerEntry.currency)
        )
    ).all()
    currency_totals: dict[str, dict[str, Any]] = {}
    all_currencies_balanced = True
    for curr, d_sum, c_sum in currency_rows:
        d_int, c_int = int(d_sum), int(c_sum)
        bal_ok = d_int == c_int
        if not bal_ok:
            all_currencies_balanced = False
        currency_totals[curr] = {
            "total_debits_minor": d_int,
            "total_credits_minor": c_int,
            "is_balanced": bal_ok,
        }

    unbalanced_tx_rows = (
        await session.execute(
            select(LedgerEntry.transaction_id)
            .group_by(LedgerEntry.transaction_id)
            .having(
                (func.count(LedgerEntry.id) < 2)
                | (
                    func.coalesce(
                        func.sum(
                            case((LedgerEntry.entry_type == EntryType.DEBIT.value, LedgerEntry.amount_minor), else_=0)
                        ),
                        0,
                    )
                    != func.coalesce(
                        func.sum(
                            case((LedgerEntry.entry_type == EntryType.CREDIT.value, LedgerEntry.amount_minor), else_=0)
                        ),
                        0,
                    )
                )
            )
        )
    ).all()

    entry_sums_res = await session.execute(
        select(
            LedgerEntry.account_id,
            func.coalesce(
                func.sum(case((LedgerEntry.entry_type == EntryType.DEBIT.value, LedgerEntry.amount_minor), else_=0)),
                0,
            ),
            func.coalesce(
                func.sum(case((LedgerEntry.entry_type == EntryType.CREDIT.value, LedgerEntry.amount_minor), else_=0)),
                0,
            ),
        ).group_by(LedgerEntry.account_id)
    )
    entry_sums_map = {aid: (int(d), int(c)) for aid, d, c in entry_sums_res.all()}

    acct_bal_rows = (
        await session.execute(
            select(LedgerAccount, WalletBalance).join(WalletBalance, WalletBalance.account_id == LedgerAccount.id)
        )
    ).all()
    projection_mismatches: list[dict[str, Any]] = []
    negative_user_balances: list[dict[str, Any]] = []
    for acct, wb in acct_bal_rows:
        d_tot, c_tot = entry_sums_map.get(acct.id, (0, 0))
        expected = (
            (d_tot - c_tot) if acct.normal_balance == NormalBalance.DEBIT.value else (c_tot - d_tot)
        )
        if wb.balance_minor != expected:
            projection_mismatches.append(
                {
                    "account_id": str(acct.id),
                    "account_code": acct.account_code,
                    "currency": acct.currency,
                    "projected_minor": wb.balance_minor,
                    "ledger_expected_minor": expected,
                }
            )
        if wb.wallet_id is not None and wb.balance_minor < 0:
            negative_user_balances.append(
                {
                    "wallet_id": str(wb.wallet_id),
                    "account_id": str(acct.id),
                    "currency": acct.currency,
                    "balance_minor": wb.balance_minor,
                }
            )

    ledger_integrity = {
        "is_healthy": (
            all_currencies_balanced
            and len(unbalanced_tx_rows) == 0
            and len(projection_mismatches) == 0
            and len(negative_user_balances) == 0
        ),
        "currency_totals": currency_totals,
        "unbalanced_transaction_count": len(unbalanced_tx_rows),
        "projection_mismatch_count": len(projection_mismatches),
        "projection_mismatches": projection_mismatches[:20],
        "negative_user_balance_count": len(negative_user_balances),
        "accounts_checked": len(acct_bal_rows),
    }

    run.completed_at = datetime.now(UTC)
    run.total_checked = total_checked
    run.matched_count = matched
    run.unmatched_count = unmatched
    run.amount_mismatch_count = amount_mismatch
    run.status_mismatch_count = status_mismatch
    run.status = "COMPLETED"
    run.details_json = ledger_integrity
    await session.flush()

    open_count = int(
        (
            await session.execute(
                select(func.count(ReconciliationDiscrepancy.id)).where(
                    ReconciliationDiscrepancy.resolution_status
                    == DiscrepancyResolutionStatus.OPEN.value
                )
            )
        ).scalar_one()
    )
    RECON_OPEN_DISCREPANCIES.set(open_count)

    await record_audit_log(
        session,
        actor_user_id=triggered_by_user_id,
        actor_role="ADMIN",
        action="RECONCILIATION_RUN_COMPLETED",
        target_type="RECONCILIATION_RUN",
        target_id=str(run.id),
        new_state={
            "total_checked": total_checked,
            "matched": matched,
            "unmatched": unmatched,
            "status_mismatch": status_mismatch,
            "amount_mismatch": amount_mismatch,
            "ledger_healthy": ledger_integrity["is_healthy"],
        },
    )

    return {
        "run_id": str(run.id),
        "status": run.status,
        "total_checked": run.total_checked,
        "matched_count": run.matched_count,
        "unmatched_count": run.unmatched_count,
        "amount_mismatch_count": run.amount_mismatch_count,
        "status_mismatch_count": run.status_mismatch_count,
        "open_discrepancies": open_count,
        "ledger_integrity": ledger_integrity,
        "completed_at": run.completed_at.isoformat(),
    }


async def resolve_discrepancy(
    session: AsyncSession,
    *,
    discrepancy_id: uuid.UUID,
    action: str,
    note: str,
    actor_user_id: uuid.UUID,
    actor_role: str,
) -> dict[str, Any]:
    """Execute controlled, evidence-verified recovery or administrative resolution for a discrepancy."""
    disc_res = await session.execute(
        select(ReconciliationDiscrepancy)
        .where(ReconciliationDiscrepancy.id == discrepancy_id)
        .with_for_update()
    )
    disc = disc_res.scalar_one_or_none()
    if disc is None:
        raise NotFoundError("DISCREPANCY_NOT_FOUND", "Reconciliation discrepancy not found.")
    if disc.resolution_status != DiscrepancyResolutionStatus.OPEN.value:
        raise ConflictError("DISCREPANCY_ALREADY_RESOLVED", f"Discrepancy is already '{disc.resolution_status}'.")

    action_norm = action.strip().upper()
    now = datetime.now(UTC)

    if action_norm == "IGNORE":
        disc.resolution_status = DiscrepancyResolutionStatus.RESOLVED_IGNORED.value
    elif action_norm == "ESCALATE":
        disc.resolution_status = DiscrepancyResolutionStatus.ESCALATED.value
    elif action_norm == "RECOVER":
        if disc.internal_transaction_id is None:
            raise ValidationError(
                "CANNOT_AUTO_RECOVER_MISSING_INTERNAL",
                "Missing internal transaction requires manual finance investigation before crediting.",
            )
        ptx = (
            await session.execute(
                select(ProviderTransaction).where(
                    ProviderTransaction.provider_reference == disc.provider_reference
                )
            )
        ).scalar_one_or_none()
        itx = (
            await session.execute(
                select(LedgerTransaction)
                .where(LedgerTransaction.id == disc.internal_transaction_id)
                .with_for_update()
            )
        ).scalar_one_or_none()

        if ptx is None or itx is None:
            raise NotFoundError("RECOVERY_RECORDS_MISSING", "Provider or internal record missing.")
        if ptx.amount_minor != itx.amount_minor or ptx.currency != itx.currency:
            raise ConflictError(
                "AMOUNT_MISMATCH_REQUIRES_MANUAL_REVIEW",
                "Cannot auto-recover when provider and internal amounts differ.",
            )
        if ptx.status not in ("SUCCEEDED", "FAILED"):
            raise ConflictError(
                "PROVIDER_STATUS_NOT_FINAL",
                f"Provider status is '{ptx.status}'; wait for terminal provider evidence before recovery.",
            )

        if itx.tx_type == TransactionType.FUNDING.value:
            await _handle_funding_webhook(
                session,
                tx=itx,
                reported_status=ptx.status,
                reason=f"Reconciliation recovery: {note}",
            )
        elif itx.tx_type == TransactionType.WITHDRAWAL.value:
            await _handle_withdrawal_webhook(
                session,
                tx=itx,
                reported_status=ptx.status,
                reason=f"Reconciliation recovery: {note}",
            )
        disc.resolution_status = DiscrepancyResolutionStatus.RESOLVED_RECOVERED.value
    else:
        raise ValidationError("INVALID_RECOVERY_ACTION", "Action must be RECOVER, IGNORE, or ESCALATE.")

    disc.resolution_note = note
    disc.resolved_by_user_id = actor_user_id
    disc.resolved_at = now
    await session.flush()

    open_count = int(
        (
            await session.execute(
                select(func.count(ReconciliationDiscrepancy.id)).where(
                    ReconciliationDiscrepancy.resolution_status
                    == DiscrepancyResolutionStatus.OPEN.value
                )
            )
        ).scalar_one()
    )
    RECON_OPEN_DISCREPANCIES.set(open_count)

    await record_audit_log(
        session,
        actor_user_id=actor_user_id,
        actor_role=actor_role,
        action=f"RECONCILIATION_DISCREPANCY_{action_norm}",
        target_type="RECONCILIATION_DISCREPANCY",
        target_id=str(disc.id),
        reason=note,
        new_state={
            "resolution_status": disc.resolution_status,
            "provider_reference": disc.provider_reference,
            "amount_formatted": format_minor(disc.provider_amount_minor or disc.internal_amount_minor or 0, disc.currency),
        },
    )

    return {
        "id": str(disc.id),
        "provider_reference": disc.provider_reference,
        "resolution_status": disc.resolution_status,
        "resolution_note": disc.resolution_note,
        "resolved_at": disc.resolved_at.isoformat() if disc.resolved_at else None,
    }
