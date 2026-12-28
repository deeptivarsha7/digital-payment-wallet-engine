import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, case, exists, func, or_, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.database import get_session_factory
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
from nexora.modules.provider_sim.service import (
    apply_provider_funding_settlement,
    apply_provider_withdrawal_settlement,
)
from nexora.modules.reconciliation.models import (
    ReconciliationCheckpoint,
    ReconciliationDiscrepancy,
    ReconciliationRun,
)


def _compute_discrepancy_severity(
    discrepancy_type: str,
    provider_amount_minor: int | None,
    internal_amount_minor: int | None,
) -> str:
    if discrepancy_type in (
        DiscrepancyType.AMOUNT_MISMATCH.value,
        DiscrepancyType.MISSING_INTERNAL.value,
        DiscrepancyType.MISSING_PROVIDER.value,
    ):
        return "HIGH"
    amt = provider_amount_minor or internal_amount_minor or 0
    if amt >= 1_000_000:
        return "HIGH"
    return "MEDIUM"


async def _insert_open_discrepancy_if_absent(
    session: AsyncSession,
    *,
    run_id: uuid.UUID,
    provider_reference: str,
    internal_transaction_id: uuid.UUID | None,
    discrepancy_type: str,
    provider_status: str | None,
    internal_status: str | None,
    provider_amount_minor: int | None,
    internal_amount_minor: int | None,
    currency: str,
) -> None:
    """Persist an OPEN discrepancy idempotently under concurrent reconciliation runs."""
    severity = _compute_discrepancy_severity(
        discrepancy_type, provider_amount_minor, internal_amount_minor
    )
    stmt = (
        pg_insert(ReconciliationDiscrepancy)
        .values(
            id=uuid.uuid4(),
            run_id=run_id,
            provider_reference=provider_reference,
            internal_transaction_id=internal_transaction_id,
            discrepancy_type=discrepancy_type,
            provider_status=provider_status,
            internal_status=internal_status,
            provider_amount_minor=provider_amount_minor,
            internal_amount_minor=internal_amount_minor,
            currency=currency,
            severity=severity,
            resolution_status=DiscrepancyResolutionStatus.OPEN.value,
            created_at=datetime.now(UTC),
        )
        .on_conflict_do_nothing(
            index_elements=["provider_reference", "discrepancy_type"],
            index_where=text("resolution_status = 'OPEN'"),
        )
    )
    await session.execute(stmt)


async def run_reconciliation(
    session: AsyncSession,
    *,
    triggered_by_user_id: uuid.UUID | None,
    window_hours: int | None = None,
    batch_size: int = 500,
) -> dict[str, Any]:
    """
    Compare external provider records against internal ledger transactions using keyset
    pagination, SQL anti-join missing-provider detection, and optional time-windowing,
    then verify internal ledger & projection invariants.
    """
    run = ReconciliationRun(
        triggered_by_user_id=triggered_by_user_id,
        status="RUNNING",
    )
    session.add(run)
    await session.flush()

    since_cutoff = datetime.now(UTC) - timedelta(hours=window_hours) if window_hours else None

    total_checked = 0
    matched = 0
    unmatched = 0
    amount_mismatch = 0
    status_mismatch = 0

    # Keyset-paginated scan of ProviderTransaction -> indexed bulk lookup of LedgerTransaction & OPEN discrepancies
    last_created_at: datetime | None = None
    last_id: uuid.UUID | None = None
    last_provider_ref: str | None = None

    while True:
        ptx_stmt = select(ProviderTransaction)
        if since_cutoff is not None:
            ptx_stmt = ptx_stmt.where(ProviderTransaction.created_at >= since_cutoff)
        if last_created_at is not None and last_id is not None:
            ptx_stmt = ptx_stmt.where(
                or_(
                    ProviderTransaction.created_at > last_created_at,
                    and_(
                        ProviderTransaction.created_at == last_created_at,
                        ProviderTransaction.id > last_id,
                    ),
                )
            )
        ptx_stmt = ptx_stmt.order_by(ProviderTransaction.created_at.asc(), ProviderTransaction.id.asc()).limit(batch_size)
        batch_ptxs = (await session.execute(ptx_stmt)).scalars().all()
        if not batch_ptxs:
            break

        last_created_at = batch_ptxs[-1].created_at
        last_id = batch_ptxs[-1].id
        last_provider_ref = batch_ptxs[-1].provider_reference
        batch_refs = [ptx.provider_reference for ptx in batch_ptxs]

        itx_res = await session.execute(
            select(LedgerTransaction).where(LedgerTransaction.external_reference.in_(batch_refs))
        )
        internal_by_ref = {
            tx.external_reference: tx for tx in itx_res.scalars().all() if tx.external_reference
        }

        open_existing_res = await session.execute(
            select(ReconciliationDiscrepancy.provider_reference, ReconciliationDiscrepancy.discrepancy_type).where(
                ReconciliationDiscrepancy.provider_reference.in_(batch_refs),
                ReconciliationDiscrepancy.resolution_status == DiscrepancyResolutionStatus.OPEN.value,
            )
        )
        open_pairs = {(ref, dtype) for ref, dtype in open_existing_res.all()}

        for ptx in batch_ptxs:
            total_checked += 1
            itx = internal_by_ref.get(ptx.provider_reference)
            if itx is None:
                unmatched += 1
                dtype = DiscrepancyType.MISSING_INTERNAL.value
                if (ptx.provider_reference, dtype) not in open_pairs:
                    open_pairs.add((ptx.provider_reference, dtype))
                    await _insert_open_discrepancy_if_absent(
                        session,
                        run_id=run.id,
                        provider_reference=ptx.provider_reference,
                        internal_transaction_id=None,
                        discrepancy_type=dtype,
                        provider_status=ptx.status,
                        internal_status=None,
                        provider_amount_minor=ptx.amount_minor,
                        internal_amount_minor=None,
                        currency=ptx.currency,
                    )
                continue

            if ptx.amount_minor != itx.amount_minor or ptx.currency != itx.currency:
                amount_mismatch += 1
                dtype = DiscrepancyType.AMOUNT_MISMATCH.value
                if (ptx.provider_reference, dtype) not in open_pairs:
                    open_pairs.add((ptx.provider_reference, dtype))
                    await _insert_open_discrepancy_if_absent(
                        session,
                        run_id=run.id,
                        provider_reference=ptx.provider_reference,
                        internal_transaction_id=itx.id,
                        discrepancy_type=dtype,
                        provider_status=ptx.status,
                        internal_status=itx.status,
                        provider_amount_minor=ptx.amount_minor,
                        internal_amount_minor=itx.amount_minor,
                        currency=ptx.currency,
                    )
                continue

            is_status_aligned = (
                (ptx.status == "SUCCEEDED" and itx.status == TransactionStatus.SUCCEEDED.value)
                or (ptx.status == "FAILED" and itx.status == TransactionStatus.FAILED.value)
                or (
                    ptx.status == "FAILED"
                    and ptx.failure_reason == "CUSTOMER_CANCELLED"
                    and itx.status == TransactionStatus.CANCELLED.value
                )
                or (
                    ptx.status == "UNKNOWN"
                    and itx.status == TransactionStatus.UNKNOWN.value
                )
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
                dtype = DiscrepancyType.STATUS_MISMATCH.value
                if (ptx.provider_reference, dtype) not in open_pairs:
                    open_pairs.add((ptx.provider_reference, dtype))
                    await _insert_open_discrepancy_if_absent(
                        session,
                        run_id=run.id,
                        provider_reference=ptx.provider_reference,
                        internal_transaction_id=itx.id,
                        discrepancy_type=dtype,
                        provider_status=ptx.status,
                        internal_status=itx.status,
                        provider_amount_minor=ptx.amount_minor,
                        internal_amount_minor=itx.amount_minor,
                        currency=ptx.currency,
                    )
                continue

            matched += 1

    # Keyset-paginated SQL anti-join scan of internal external-ref transactions lacking a provider record
    itx_last_created: datetime | None = None
    itx_last_id: uuid.UUID | None = None
    while True:
        itx_stmt = select(LedgerTransaction).where(
            LedgerTransaction.tx_type.in_(
                [TransactionType.FUNDING.value, TransactionType.WITHDRAWAL.value]
            ),
            LedgerTransaction.external_reference.is_not(None),
            ~exists().where(
                ProviderTransaction.provider_reference == LedgerTransaction.external_reference
            ),
        )
        if since_cutoff is not None:
            itx_stmt = itx_stmt.where(LedgerTransaction.created_at >= since_cutoff)
        if itx_last_created is not None and itx_last_id is not None:
            itx_stmt = itx_stmt.where(
                or_(
                    LedgerTransaction.created_at > itx_last_created,
                    and_(
                        LedgerTransaction.created_at == itx_last_created,
                        LedgerTransaction.id > itx_last_id,
                    ),
                )
            )
        itx_stmt = itx_stmt.order_by(LedgerTransaction.created_at.asc(), LedgerTransaction.id.asc()).limit(batch_size)
        batch_itxs = (await session.execute(itx_stmt)).scalars().all()
        if not batch_itxs:
            break

        itx_last_created = batch_itxs[-1].created_at
        itx_last_id = batch_itxs[-1].id
        missing_refs = [tx.external_reference for tx in batch_itxs if tx.external_reference]
        if missing_refs:
            open_missing = set(
                (
                    await session.execute(
                        select(ReconciliationDiscrepancy.provider_reference).where(
                            ReconciliationDiscrepancy.provider_reference.in_(missing_refs),
                            ReconciliationDiscrepancy.discrepancy_type == DiscrepancyType.MISSING_PROVIDER.value,
                            ReconciliationDiscrepancy.resolution_status == DiscrepancyResolutionStatus.OPEN.value,
                        )
                    )
                )
                .scalars()
                .all()
            )
            for itx in batch_itxs:
                ref = itx.external_reference
                if ref:
                    total_checked += 1
                    unmatched += 1
                    if ref not in open_missing:
                        open_missing.add(ref)
                        await _insert_open_discrepancy_if_absent(
                            session,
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

    # Internal accounting integrity checks inside a single PostgreSQL REPEATABLE READ MVCC snapshot
    # so concurrent committed transfers between statements cannot produce false projection drift.
    snap_factory = get_session_factory()
    async with snap_factory() as snap_session:
        await snap_session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        currency_rows = (
            await snap_session.execute(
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
            await snap_session.execute(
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

        entry_sums_res = await snap_session.execute(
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
            await snap_session.execute(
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
        await snap_session.rollback()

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
    run.details_json = {
        "ledger_integrity": ledger_integrity,
        "provider_settlement": {
            "window_hours": window_hours,
            "batch_size": batch_size,
            "total_checked": total_checked,
            "matched_count": matched,
            "unmatched_count": unmatched,
            "amount_mismatch_count": amount_mismatch,
            "status_mismatch_count": status_mismatch,
        },
    }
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

    checkpoint_stmt = (
        pg_insert(ReconciliationCheckpoint)
        .values(
            id=uuid.uuid4(),
            provider_name="SIMULATED_RAIL",
            last_window_end=run.completed_at,
            last_provider_ref=last_provider_ref,
            last_run_id=run.id,
            updated_at=run.completed_at,
        )
        .on_conflict_do_update(
            index_elements=["provider_name"],
            set_={
                "last_window_end": run.completed_at,
                "last_provider_ref": func.coalesce(last_provider_ref, ReconciliationCheckpoint.last_provider_ref),
                "last_run_id": run.id,
                "updated_at": run.completed_at,
            },
        )
    )
    await session.execute(checkpoint_stmt)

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
        "provider_settlement": run.details_json["provider_settlement"],
        "completed_at": run.completed_at.isoformat(),
    }


def _validate_provider_evidence(
    itx: LedgerTransaction,
    ptx: ProviderTransaction | None,
) -> tuple[str, str] | None:
    """
    Shared evidence verification for BOTH automatic UNKNOWN recovery and manual dispute/recon RECOVER.
    Returns None when provider evidence is terminal and matches internal transaction identity & amount,
    or (error_code, error_message) otherwise.
    """
    if ptx is None:
        return ("RECOVERY_RECORDS_MISSING", "Provider transaction record is missing.")
    if ptx.status not in ("SUCCEEDED", "FAILED"):
        return (
            "PROVIDER_STATUS_NOT_FINAL",
            f"Provider status is '{ptx.status}'; wait for terminal provider evidence before recovery.",
        )
    if ptx.operation_type != itx.tx_type:
        return (
            "PROVIDER_OPERATION_MISMATCH",
            f"Provider operation '{ptx.operation_type}' does not match internal tx type '{itx.tx_type}'.",
        )
    if itx.external_reference and ptx.provider_reference != itx.external_reference:
        return (
            "PROVIDER_REFERENCE_MISMATCH",
            "Provider reference does not match internal transaction external_reference.",
        )
    if ptx.internal_transaction_id is not None and ptx.internal_transaction_id != itx.id:
        return (
            "PROVIDER_TX_IDENTITY_MISMATCH",
            "Provider record belongs to a different internal transaction ID.",
        )
    if ptx.amount_minor != itx.amount_minor or ptx.currency != itx.currency:
        return (
            "AMOUNT_MISMATCH_REQUIRES_MANUAL_REVIEW",
            "Cannot auto-recover when provider and internal amounts or currencies differ.",
        )
    return None


async def recover_stuck_unknown_transactions(
    session: AsyncSession,
    *,
    older_than_minutes: int = 5,
    limit: int = 100,
) -> dict[str, int]:
    """
    Investigate transactions stuck in UNKNOWN by querying authoritative provider status.
    Never releases a withdrawal hold simply because time elapsed; only settles or releases
    when provider reports an authoritative SUCCEEDED or FAILED outcome.
    """
    cutoff = datetime.now(UTC) - timedelta(minutes=older_than_minutes)
    stuck_res = await session.execute(
        select(LedgerTransaction)
        .where(
            LedgerTransaction.status == TransactionStatus.UNKNOWN.value,
            LedgerTransaction.tx_type.in_(
                [TransactionType.FUNDING.value, TransactionType.WITHDRAWAL.value]
            ),
            LedgerTransaction.external_reference.is_not(None),
            LedgerTransaction.updated_at <= cutoff,
        )
        .order_by(LedgerTransaction.updated_at.asc())
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    stuck_txs = stuck_res.scalars().all()
    if not stuck_txs:
        return {"inspected": 0, "settled": 0, "failed_released": 0, "still_pending": 0}

    refs = [t.external_reference for t in stuck_txs if t.external_reference]
    ptx_res = await session.execute(
        select(ProviderTransaction).where(ProviderTransaction.provider_reference.in_(refs))
    )
    ptx_map = {p.provider_reference: p for p in ptx_res.scalars().all()}

    settled = 0
    failed_released = 0
    still_pending = 0
    for tx in stuck_txs:
        ptx = ptx_map.get(tx.external_reference or "")
        if _validate_provider_evidence(tx, ptx) is not None or ptx is None:
            still_pending += 1
            continue
        if tx.tx_type == TransactionType.FUNDING.value:
            await apply_provider_funding_settlement(
                session,
                tx=tx,
                reported_status=ptx.status,
                reason="Stuck UNKNOWN auto-recovery against authoritative provider record",
            )
        else:
            await apply_provider_withdrawal_settlement(
                session,
                tx=tx,
                reported_status=ptx.status,
                reason="Stuck UNKNOWN auto-recovery against authoritative provider record",
            )
        if ptx.status == "SUCCEEDED":
            settled += 1
        else:
            failed_released += 1
        await record_audit_log(
            session,
            actor_user_id=None,
            actor_role="SYSTEM",
            action="STUCK_UNKNOWN_RECOVERED",
            target_type="TRANSACTION",
            target_id=str(tx.id),
            reason=f"Resolved UNKNOWN transaction to {ptx.status} from provider record {ptx.provider_reference}",
        )

    await session.flush()
    return {
        "inspected": len(stuck_txs),
        "settled": settled,
        "failed_released": failed_released,
        "still_pending": still_pending,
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
        err_evidence = _validate_provider_evidence(itx, ptx)
        if err_evidence is not None:
            err_code, err_msg = err_evidence
            raise ConflictError(err_code, err_msg)

        if itx.tx_type == TransactionType.FUNDING.value:
            await apply_provider_funding_settlement(
                session,
                tx=itx,
                reported_status=ptx.status,
                reason=f"Reconciliation recovery: {note}",
            )
        elif itx.tx_type == TransactionType.WITHDRAWAL.value:
            await apply_provider_withdrawal_settlement(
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
