import secrets
import uuid
import zlib
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import case, func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.enums import (
    ACCOUNT_TYPE_DEFAULTS,
    ALLOWED_TX_TRANSITIONS,
    EntryType,
    LedgerAccountType,
    NormalBalance,
    OutboxStatus,
    TransactionStatus,
    TransactionType,
)
from nexora.core.exceptions import (
    InsufficientFundsError,
    LedgerInvariantError,
    NotFoundError,
    StateTransitionError,
)
from nexora.core.logging import request_id_ctx
from nexora.core.metrics import TRANSACTIONS_TOTAL
from nexora.core.money import validate_currency, validate_positive_minor
from nexora.modules.account.models import LedgerAccount, WalletBalance
from nexora.modules.ledger.invariants import validate_posting_template
from nexora.modules.ledger.models import LedgerEntry, LedgerPostingBatch, LedgerTransaction
from nexora.modules.outbox.models import OutboxEvent
from nexora.modules.transaction.models import TransactionStateHistory

SYSTEM_ACCOUNT_TYPES: tuple[LedgerAccountType, ...] = (
    LedgerAccountType.SYSTEM_EXTERNAL_FUNDING,
    LedgerAccountType.SYSTEM_EXTERNAL_WITHDRAWAL,
    LedgerAccountType.SYSTEM_FEE_REVENUE,
    LedgerAccountType.SYSTEM_SETTLEMENT_CLEARING,
    LedgerAccountType.SYSTEM_FX_LIQUIDITY,
    LedgerAccountType.SYSTEM_ADJUSTMENT,
)


def generate_reference(prefix: str = "TXN") -> str:
    stamp = datetime.now(UTC).strftime("%Y%m%d%H%M%S%f")[:-3]
    rand = secrets.token_hex(6).upper()
    return f"{prefix}-{stamp}-{rand}"


@dataclass(frozen=True)
class LedgerLeg:
    account_id: uuid.UUID
    entry_type: EntryType
    amount_minor: int
    description: str | None = None


@dataclass(frozen=True)
class OutboxEventSpec:
    aggregate_type: str
    event_type: str
    topic: str
    payload: dict[str, Any]
    partition_key: str | None = None


SHARDED_CLEARING_TYPES: frozenset[LedgerAccountType] = frozenset(
    {
        LedgerAccountType.SYSTEM_EXTERNAL_FUNDING,
        LedgerAccountType.SYSTEM_EXTERNAL_WITHDRAWAL,
        LedgerAccountType.SYSTEM_SETTLEMENT_CLEARING,
        LedgerAccountType.SYSTEM_FX_LIQUIDITY,
    }
)
CLEARING_SHARD_COUNT = 8


async def ensure_system_accounts(
    session: AsyncSession,
    currency: str,
    *,
    shard_key: uuid.UUID | str | None = None,
) -> dict[LedgerAccountType, LedgerAccount]:
    """
    Ensure system contra/clearing ledger accounts exist for the given currency.
    Clearing accounts are deterministically sharded across 8 buckets (S0..S7) by wallet/entity
    so concurrent deposits/withdrawals do not serialize on a single hot-wallet lock.
    """
    spec = validate_currency(currency)
    curr = spec.code
    shard_idx = zlib.crc32(str(shard_key).encode("utf-8")) % CLEARING_SHARD_COUNT if shard_key is not None else 0
    result: dict[LedgerAccountType, LedgerAccount] = {}

    for acct_type in SYSTEM_ACCOUNT_TYPES:
        code = (
            f"{acct_type.value}:{curr}:S{shard_idx}"
            if acct_type in SHARDED_CLEARING_TYPES
            else f"{acct_type.value}:{curr}"
        )
        cat, norm = ACCOUNT_TYPE_DEFAULTS[acct_type]
        res = await session.execute(select(LedgerAccount).where(LedgerAccount.account_code == code))
        acct = res.scalar_one_or_none()
        if acct is None:
            new_id = uuid.uuid4()
            stmt = (
                pg_insert(LedgerAccount)
                .values(
                    id=new_id,
                    account_code=code,
                    wallet_id=None,
                    account_type=acct_type.value,
                    accounting_category=cat.value,
                    normal_balance=norm.value,
                    currency=curr,
                    is_system=True,
                    allow_negative=True,
                )
                .on_conflict_do_nothing(index_elements=["account_code"])
            )
            await session.execute(stmt)
            res = await session.execute(select(LedgerAccount).where(LedgerAccount.account_code == code))
            acct = res.scalar_one()

            await session.execute(
                text(
                    "SELECT fn_init_wallet_balance_projection(:account_id, :wallet_id, :currency)"
                ),
                {"account_id": acct.id, "wallet_id": None, "currency": curr},
            )
        result[acct_type] = acct

    await session.flush()
    return result


async def get_wallet_accounts(
    session: AsyncSession, wallet_id: uuid.UUID
) -> tuple[LedgerAccount, LedgerAccount]:
    """Return (WALLET_AVAILABLE, WALLET_HELD) ledger accounts for a wallet."""
    res = await session.execute(
        select(LedgerAccount).where(LedgerAccount.wallet_id == wallet_id)
    )
    accounts = {a.account_type: a for a in res.scalars().all()}
    avail = accounts.get(LedgerAccountType.WALLET_AVAILABLE.value)
    held = accounts.get(LedgerAccountType.WALLET_HELD.value)
    if avail is None or held is None:
        raise NotFoundError("WALLET_ACCOUNTS_MISSING", f"Ledger accounts missing for wallet {wallet_id}.")
    return avail, held


def append_outbox_event(
    session: AsyncSession,
    *,
    aggregate_type: str,
    aggregate_id: str,
    event_type: str,
    topic: str,
    payload: dict[str, Any],
    partition_key: str | None = None,
) -> OutboxEvent:
    """Insert an outbox event within the caller's ACID transaction, propagating X-Request-ID."""
    enriched_payload = dict(payload)
    req_id = request_id_ctx.get("-")
    if req_id and req_id != "-" and "request_id" not in enriched_payload:
        enriched_payload["request_id"] = req_id
    ev = OutboxEvent(
        aggregate_type=aggregate_type,
        aggregate_id=aggregate_id,
        event_type=event_type,
        topic=topic,
        partition_key=partition_key or aggregate_id,
        payload=enriched_payload,
        status=OutboxStatus.PENDING.value,
        retry_count=0,
    )
    session.add(ev)
    return ev


async def create_pending_transaction(
    session: AsyncSession,
    *,
    tx_type: TransactionType,
    status: TransactionStatus,
    currency: str,
    amount_minor: int,
    initiator_user_id: uuid.UUID | None,
    source_wallet_id: uuid.UUID | None = None,
    destination_wallet_id: uuid.UUID | None = None,
    related_transaction_id: uuid.UUID | None = None,
    external_reference: str | None = None,
    category: str = "OTHER",
    description: str | None = None,
    metadata: dict[str, Any] | None = None,
    actor_id: uuid.UUID | None = None,
    reason: str = "Transaction initiated",
    reference: str | None = None,
) -> LedgerTransaction:
    """Create a non-posted transaction header (e.g. PENDING funding before webhook confirmation)."""
    spec = validate_currency(currency)
    validate_positive_minor(amount_minor)
    now = datetime.now(UTC)
    tx = LedgerTransaction(
        reference=reference or generate_reference(tx_type.value[:3]),
        tx_type=tx_type.value,
        status=status.value,
        currency=spec.code,
        amount_minor=amount_minor,
        fee_minor=0,
        refunded_amount_minor=0,
        initiator_user_id=initiator_user_id,
        source_wallet_id=source_wallet_id,
        destination_wallet_id=destination_wallet_id,
        related_transaction_id=related_transaction_id,
        external_reference=external_reference,
        category=category,
        description=description,
        metadata_json=metadata or {},
        created_at=now,
        updated_at=now,
    )
    session.add(tx)
    await session.flush()

    history = TransactionStateHistory(
        transaction_id=tx.id,
        from_status=None,
        to_status=status.value,
        reason=reason,
        actor_id=actor_id or initiator_user_id,
        metadata_json={},
        created_at=now,
    )
    session.add(history)
    await session.flush()
    TRANSACTIONS_TOTAL.labels(tx_type=tx.tx_type, status=tx.status, currency=tx.currency).inc()
    return tx


async def transition_transaction_status(
    session: AsyncSession,
    *,
    transaction: LedgerTransaction,
    to_status: TransactionStatus,
    reason: str,
    actor_id: uuid.UUID | None = None,
    metadata: dict[str, Any] | None = None,
) -> LedgerTransaction:
    """Validate and apply an explicit state machine transition with history audit."""
    current = TransactionStatus(transaction.status)
    if current == to_status:
        return transaction
    allowed = ALLOWED_TX_TRANSITIONS.get(current, frozenset())
    if to_status not in allowed:
        raise StateTransitionError(current.value, to_status.value)

    now = datetime.now(UTC)
    transaction.status = to_status.value
    transaction.updated_at = now
    if to_status == TransactionStatus.SUCCEEDED and transaction.completed_at is None:
        transaction.completed_at = now

    session.add(
        TransactionStateHistory(
            transaction_id=transaction.id,
            from_status=current.value,
            to_status=to_status.value,
            reason=reason,
            actor_id=actor_id,
            metadata_json=metadata or {},
            created_at=now,
        )
    )
    await session.flush()
    TRANSACTIONS_TOTAL.labels(
        tx_type=transaction.tx_type, status=transaction.status, currency=transaction.currency
    ).inc()
    return transaction


async def post_double_entry_transaction(
    session: AsyncSession,
    *,
    tx_type: TransactionType,
    status: TransactionStatus,
    currency: str,
    amount_minor: int,
    legs: list[LedgerLeg],
    initiator_user_id: uuid.UUID | None,
    source_wallet_id: uuid.UUID | None = None,
    destination_wallet_id: uuid.UUID | None = None,
    related_transaction_id: uuid.UUID | None = None,
    external_reference: str | None = None,
    fee_minor: int = 0,
    category: str = "OTHER",
    description: str | None = None,
    metadata: dict[str, Any] | None = None,
    actor_id: uuid.UUID | None = None,
    existing_transaction: LedgerTransaction | None = None,
    transition_reason: str = "Ledger posted",
    outbox_spec: OutboxEventSpec | None = None,
) -> LedgerTransaction:
    """
    Atomically lock participating accounts in deterministic order, verify funds,
    record immutable balanced double-entry ledger rows, update balance projections,
    and optionally append a transactional outbox event.
    """
    spec = validate_currency(currency)
    validate_positive_minor(amount_minor)

    if len(legs) < 2:
        raise LedgerInvariantError("A double-entry transaction requires at least 2 ledger legs.")

    total_debit = 0
    total_credit = 0
    for leg in legs:
        validate_positive_minor(leg.amount_minor)
        if leg.entry_type == EntryType.DEBIT:
            total_debit += leg.amount_minor
        else:
            total_credit += leg.amount_minor

    if total_debit != total_credit:
        raise LedgerInvariantError(
            "Ledger debits must equal ledger credits.",
            details={"total_debit": total_debit, "total_credit": total_credit},
        )

    # Deterministic sorted lock ordering across all accounts prevents AB-BA deadlocks
    sorted_account_ids = sorted({leg.account_id for leg in legs}, key=lambda x: str(x))

    locked_wb_rows = (
        await session.execute(
            text("SELECT account_id, balance_minor, version FROM fn_lock_and_read_wallet_balances(:account_ids)"),
            {"account_ids": sorted_account_ids},
        )
    ).all()
    acct_rows = (
        await session.execute(select(LedgerAccount).where(LedgerAccount.id.in_(sorted_account_ids)))
    ).scalars().all()
    acct_by_id = {a.id: a for a in acct_rows}
    locked_map: dict[uuid.UUID, tuple[int, int, LedgerAccount]] = {
        aid: (int(bal_minor), int(wb_version), acct_by_id[aid])
        for aid, bal_minor, wb_version in locked_wb_rows
        if aid in acct_by_id
    }

    if len(locked_map) != len(sorted_account_ids):
        missing = [str(aid) for aid in sorted_account_ids if aid not in locked_map]
        raise LedgerInvariantError("Missing ledger accounts for posting.", details={"missing": missing})

    for acct_id in sorted_account_ids:
        _, _, acct = locked_map[acct_id]
        if acct.currency != spec.code:
            raise LedgerInvariantError(
                f"Currency mismatch on account {acct.account_code}: expected {spec.code}, got {acct.currency}"
            )

    posting_phase = validate_posting_template(
        tx_type=tx_type,
        status=status,
        amount_minor=amount_minor,
        fee_minor=fee_minor,
        source_wallet_id=source_wallet_id,
        destination_wallet_id=destination_wallet_id,
        related_transaction_id=related_transaction_id,
        leg_pairs=[(locked_map[leg.account_id][2], leg.entry_type, leg.amount_minor) for leg in legs],
        existing_transaction=existing_transaction,
    )

    # Verify original transaction identity & party ownership for compensating REFUND/REVERSAL postings
    if tx_type in (TransactionType.REFUND, TransactionType.REVERSAL) and related_transaction_id is not None:
        orig_tx = await session.get(LedgerTransaction, related_transaction_id)
        if orig_tx is None:
            raise LedgerInvariantError("Referenced original transaction for refund/reversal does not exist.")
        if orig_tx.currency != spec.code:
            raise LedgerInvariantError("Refund/reversal currency must match original transaction currency.")
        if (
            orig_tx.source_wallet_id != destination_wallet_id
            or orig_tx.destination_wallet_id != source_wallet_id
        ):
            raise LedgerInvariantError(
                "Refund/reversal wallet parties must mirror the original transaction wallets."
            )
        if amount_minor > orig_tx.amount_minor:
            raise LedgerInvariantError("Refund/reversal amount cannot exceed original transaction amount.")

    # Calculate per-leg balance progression respecting each account's normal balance (DEBIT vs CREDIT)
    running_balance: dict[uuid.UUID, int] = {
        aid: locked_map[aid][0] for aid in sorted_account_ids
    }
    leg_after_balances: list[int] = []
    for leg in legs:
        cur = running_balance[leg.account_id]
        _, _, leg_acct = locked_map[leg.account_id]
        if leg_acct.normal_balance == NormalBalance.DEBIT.value:
            delta = leg.amount_minor if leg.entry_type == EntryType.DEBIT else -leg.amount_minor
        else:
            delta = leg.amount_minor if leg.entry_type == EntryType.CREDIT else -leg.amount_minor
        nxt = cur + delta
        running_balance[leg.account_id] = nxt
        leg_after_balances.append(nxt)

    for aid, final_bal in running_balance.items():
        cur_bal, _, acct = locked_map[aid]
        if not acct.allow_negative and final_bal < 0:
            raise InsufficientFundsError(
                available_minor=cur_bal,
                requested_minor=cur_bal - final_bal,
                currency=spec.code,
            )

    now = datetime.now(UTC)
    if existing_transaction is not None:
        tx = existing_transaction
        if TransactionStatus(tx.status) != status:
            await transition_transaction_status(
                session,
                transaction=tx,
                to_status=status,
                reason=transition_reason,
                actor_id=actor_id,
            )
    else:
        tx = LedgerTransaction(
            reference=generate_reference(tx_type.value[:3]),
            tx_type=tx_type.value,
            status=status.value,
            currency=spec.code,
            amount_minor=amount_minor,
            fee_minor=fee_minor,
            refunded_amount_minor=0,
            initiator_user_id=initiator_user_id,
            source_wallet_id=source_wallet_id,
            destination_wallet_id=destination_wallet_id,
            related_transaction_id=related_transaction_id,
            external_reference=external_reference,
            category=category,
            description=description,
            metadata_json=metadata or {},
            created_at=now,
            updated_at=now,
            completed_at=now if status == TransactionStatus.SUCCEEDED else None,
        )
        session.add(tx)
        await session.flush()
        session.add(
            TransactionStateHistory(
                transaction_id=tx.id,
                from_status=None,
                to_status=status.value,
                reason=transition_reason,
                actor_id=actor_id or initiator_user_id,
                metadata_json={},
                created_at=now,
            )
        )
        TRANSACTIONS_TOTAL.labels(tx_type=tx.tx_type, status=tx.status, currency=tx.currency).inc()

    existing_batches_res = await session.execute(
        select(func.count(LedgerPostingBatch.id)).where(LedgerPostingBatch.transaction_id == tx.id)
    )
    batch_seq = int(existing_batches_res.scalar_one()) + 1
    posting_batch = LedgerPostingBatch(
        transaction_id=tx.id,
        posting_phase=posting_phase.value,
        batch_sequence=batch_seq,
        principal_minor=amount_minor,
        fee_minor=fee_minor,
        currency=spec.code,
        operation_reference=f"{tx.reference}:{posting_phase.value}:{batch_seq}:{secrets.token_hex(4).upper()}",
        status="POSTED",
        created_at=now,
    )
    session.add(posting_batch)
    await session.flush()

    for leg, after_bal in zip(legs, leg_after_balances, strict=True):
        session.add(
            LedgerEntry(
                transaction_id=tx.id,
                posting_batch_id=posting_batch.id,
                account_id=leg.account_id,
                entry_type=leg.entry_type.value,
                amount_minor=leg.amount_minor,
                currency=spec.code,
                balance_after_minor=after_bal,
                description=leg.description or description,
                created_at=now,
            )
        )

    await session.flush()

    for aid, final_bal in running_balance.items():
        _, cur_ver, _ = locked_map[aid]
        await session.execute(
            text(
                "SELECT fn_apply_wallet_balance_projection(:account_id, :expected_version, :new_balance_minor, :updated_at)"
            ),
            {
                "account_id": aid,
                "expected_version": cur_ver,
                "new_balance_minor": final_bal,
                "updated_at": now,
            },
        )

    if outbox_spec is not None:
        payload = {
            **outbox_spec.payload,
            "transaction_id": str(tx.id),
            "reference": tx.reference,
            "tx_type": tx.tx_type,
            "status": tx.status,
            "currency": tx.currency,
            "amount_minor": tx.amount_minor,
            "occurred_at": now.isoformat(),
        }
        append_outbox_event(
            session,
            aggregate_type=outbox_spec.aggregate_type,
            aggregate_id=str(tx.id),
            event_type=outbox_spec.event_type,
            topic=outbox_spec.topic,
            partition_key=outbox_spec.partition_key or str(tx.id),
            payload=payload,
        )

    await session.flush()
    return tx


async def verify_account_ledger_integrity(
    session: AsyncSession, account_id: uuid.UUID
) -> dict[str, Any]:
    """Recompute account balance from immutable ledger entries using its normal balance rule and compare with projection."""
    bal = await session.get(WalletBalance, account_id)
    acct = await session.get(LedgerAccount, account_id)
    if bal is None or acct is None:
        raise NotFoundError("LEDGER_ACCOUNT_NOT_FOUND", f"Account {account_id} not found.")

    positive_entry_type = (
        EntryType.DEBIT.value
        if acct.normal_balance == NormalBalance.DEBIT.value
        else EntryType.CREDIT.value
    )
    res = await session.execute(
        select(
            func.coalesce(
                func.sum(
                    case(
                        (LedgerEntry.entry_type == positive_entry_type, LedgerEntry.amount_minor),
                        else_=-LedgerEntry.amount_minor,
                    )
                ),
                0,
            ),
            func.count(LedgerEntry.id),
        ).where(LedgerEntry.account_id == account_id)
    )
    computed_balance, entry_count = res.one()
    computed_int = int(computed_balance)
    return {
        "account_id": str(account_id),
        "account_code": acct.account_code,
        "accounting_category": acct.accounting_category,
        "normal_balance": acct.normal_balance,
        "currency": bal.currency,
        "projected_balance_minor": bal.balance_minor,
        "ledger_computed_balance_minor": computed_int,
        "entry_count": int(entry_count),
        "is_consistent": bal.balance_minor == computed_int,
    }
