import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.enums import (
    EntryType,
    LedgerAccountType,
    SpendingCategory,
    TransactionStatus,
    TransactionType,
    WalletStatus,
)
from nexora.core.exceptions import ConflictError, NotFoundError, ValidationError
from nexora.core.money import format_minor, validate_positive_minor
from nexora.modules.account.models import LedgerAccount, WalletBalance
from nexora.modules.audit.service import record_audit_log
from nexora.modules.fx.models import FxConversion, FxQuote
from nexora.modules.fx.rates import DEFAULT_FX_FEE_BPS, calculate_fx_conversion
from nexora.modules.idempotency.service import acquire_idempotency, complete_idempotency
from nexora.modules.ledger.service import (
    LedgerLeg,
    OutboxEventSpec,
    ensure_system_accounts,
    generate_reference,
    get_wallet_accounts,
    post_double_entry_transaction,
)
from nexora.modules.risk.service import evaluate_outgoing_risk
from nexora.modules.user.models import User
from nexora.modules.wallet.service import get_owned_wallet

QUOTE_TTL_SECONDS = 90


async def create_fx_quote(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    source_currency: str,
    target_currency: str,
    gross_source_minor: int,
) -> dict[str, Any]:
    calc = calculate_fx_conversion(
        source_currency=source_currency,
        target_currency=target_currency,
        gross_source_minor=gross_source_minor,
        fee_bps=DEFAULT_FX_FEE_BPS,
    )
    now = datetime.now(UTC)
    expires_at = now + timedelta(seconds=QUOTE_TTL_SECONDS)
    quote = FxQuote(
        quote_reference=generate_reference("FXQ"),
        user_id=user_id,
        source_currency=calc.source_currency,
        target_currency=calc.target_currency,
        gross_source_minor=calc.gross_source_minor,
        fee_minor=calc.fee_minor,
        net_source_minor=calc.net_source_minor,
        target_amount_minor=calc.target_amount_minor,
        exchange_rate_str=str(calc.exchange_rate),
        fee_bps=calc.fee_bps,
        status="OPEN",
        expires_at=expires_at,
        created_at=now,
    )
    session.add(quote)
    await session.flush()
    return serialize_fx_quote(quote)


def serialize_fx_quote(q: FxQuote) -> dict[str, Any]:
    return {
        "id": str(q.id),
        "quote_reference": q.quote_reference,
        "source_currency": q.source_currency,
        "target_currency": q.target_currency,
        "gross_source_minor": q.gross_source_minor,
        "gross_source_formatted": format_minor(q.gross_source_minor, q.source_currency),
        "fee_minor": q.fee_minor,
        "fee_formatted": format_minor(q.fee_minor, q.source_currency),
        "net_source_minor": q.net_source_minor,
        "net_source_formatted": format_minor(q.net_source_minor, q.source_currency),
        "target_amount_minor": q.target_amount_minor,
        "target_amount_formatted": format_minor(q.target_amount_minor, q.target_currency),
        "exchange_rate": q.exchange_rate_str,
        "fee_bps": q.fee_bps,
        "status": q.status,
        "expires_at": q.expires_at.isoformat(),
        "created_at": q.created_at.isoformat(),
    }


async def execute_fx_conversion(
    session: AsyncSession,
    *,
    user: User,
    idempotency_key: str,
    source_wallet_id: uuid.UUID,
    destination_wallet_id: uuid.UUID,
    gross_source_minor: int,
    quote_id: uuid.UUID | None = None,
    step_up_verified: bool = False,
) -> tuple[int, dict[str, Any]]:
    """
    Execute an atomic dual-currency FX conversion across user wallets in one PostgreSQL
    transaction using global sorted UUID account locks and two balanced single-currency batches.
    """
    validate_positive_minor(gross_source_minor)

    payload_for_hash = {
        "source_wallet_id": str(source_wallet_id),
        "destination_wallet_id": str(destination_wallet_id),
        "gross_source_minor": gross_source_minor,
        "quote_id": str(quote_id) if quote_id else None,
    }
    idem = await acquire_idempotency(
        session,
        user_id=user.id,
        operation="FX_CONVERT",
        idempotency_key=idempotency_key,
        payload=payload_for_hash,
    )
    if not idem.is_new and idem.replay_body is not None:
        return idem.replay_status_code or 200, {**idem.replay_body, "idempotent_replay": True}

    if source_wallet_id == destination_wallet_id:
        raise ValidationError("FX_SAME_WALLET", "Source and destination wallets must be different.")

    source_wallet = await get_owned_wallet(session, wallet_id=source_wallet_id, user_id=user.id)
    dest_wallet = await get_owned_wallet(session, wallet_id=destination_wallet_id, user_id=user.id)

    if source_wallet.currency == dest_wallet.currency:
        raise ValidationError("FX_SAME_CURRENCY", "FX conversion requires wallets in different currencies.")
    if dest_wallet.status != WalletStatus.ACTIVE.value:
        raise ConflictError(
            "DESTINATION_WALLET_UNAVAILABLE",
            f"Destination wallet in status '{dest_wallet.status}' cannot receive funds.",
        )

    now = datetime.now(UTC)
    locked_quote: FxQuote | None = None
    if quote_id is not None:
        q_res = await session.execute(select(FxQuote).where(FxQuote.id == quote_id).with_for_update())
        locked_quote = q_res.scalar_one_or_none()
        if locked_quote is None or locked_quote.user_id != user.id:
            raise NotFoundError("FX_QUOTE_NOT_FOUND", "Locked FX quote not found.")
        if locked_quote.status != "OPEN":
            raise ConflictError("FX_QUOTE_CONSUMED", f"FX quote is already '{locked_quote.status}'.")
        if locked_quote.expires_at <= now:
            locked_quote.status = "EXPIRED"
            await session.flush()
            raise ConflictError("FX_QUOTE_EXPIRED", "FX quote expired. Refresh rate and try again.")
        if (
            locked_quote.source_currency != source_wallet.currency
            or locked_quote.target_currency != dest_wallet.currency
            or locked_quote.gross_source_minor != gross_source_minor
        ):
            raise ValidationError("FX_QUOTE_MISMATCH", "FX quote parameters do not match conversion request.")
        fee_minor = locked_quote.fee_minor
        net_source_minor = locked_quote.net_source_minor
        target_amount_minor = locked_quote.target_amount_minor
        rate_str = locked_quote.exchange_rate_str
        fee_bps = locked_quote.fee_bps
    else:
        calc = calculate_fx_conversion(
            source_currency=source_wallet.currency,
            target_currency=dest_wallet.currency,
            gross_source_minor=gross_source_minor,
            fee_bps=DEFAULT_FX_FEE_BPS,
        )
        fee_minor = calc.fee_minor
        net_source_minor = calc.net_source_minor
        target_amount_minor = calc.target_amount_minor
        rate_str = str(calc.exchange_rate)
        fee_bps = calc.fee_bps

    risk_res = await evaluate_outgoing_risk(
        session,
        user_id=user.id,
        wallet=source_wallet,
        operation="FX_CONVERT",
        amount_minor=gross_source_minor,
        currency=source_wallet.currency,
        destination_wallet_id=dest_wallet.id,
        step_up_verified=step_up_verified,
        enforce=True,
    )

    src_avail, _ = await get_wallet_accounts(session, source_wallet.id)
    dst_avail, _ = await get_wallet_accounts(session, dest_wallet.id)
    sys_src = await ensure_system_accounts(session, source_wallet.currency, shard_key=source_wallet.id)
    sys_dst = await ensure_system_accounts(session, dest_wallet.currency, shard_key=dest_wallet.id)

    # Acquire ALL locks across both currencies in ONE deterministic UUID order first
    # so bidirectional swaps (INR->USD and USD->INR) cannot AB-BA deadlock across post calls.
    all_acct_ids = sorted(
        {
            src_avail.id,
            sys_src[LedgerAccountType.SYSTEM_FX_LIQUIDITY].id,
            sys_src[LedgerAccountType.SYSTEM_FEE_REVENUE].id,
            sys_dst[LedgerAccountType.SYSTEM_FX_LIQUIDITY].id,
            dst_avail.id,
        },
        key=lambda x: str(x),
    )
    await session.execute(
        select(WalletBalance, LedgerAccount)
        .join(LedgerAccount, LedgerAccount.id == WalletBalance.account_id)
        .where(WalletBalance.account_id.in_(all_acct_ids))
        .order_by(WalletBalance.account_id.asc())
        .with_for_update()
    )

    conv_ref = generate_reference("FXC")
    rate_display = f"{Decimal(rate_str):.6f}"

    sell_legs: list[LedgerLeg] = [
        LedgerLeg(
            account_id=src_avail.id,
            entry_type=EntryType.DEBIT,
            amount_minor=gross_source_minor,
            description=f"FX sell {format_minor(gross_source_minor, source_wallet.currency)} -> {dest_wallet.currency}",
        ),
        LedgerLeg(
            account_id=sys_src[LedgerAccountType.SYSTEM_FX_LIQUIDITY].id,
            entry_type=EntryType.CREDIT,
            amount_minor=net_source_minor,
            description=f"FX liquidity intake ({conv_ref})",
        ),
    ]
    if fee_minor > 0:
        sell_legs.append(
            LedgerLeg(
                account_id=sys_src[LedgerAccountType.SYSTEM_FEE_REVENUE].id,
                entry_type=EntryType.CREDIT,
                amount_minor=fee_minor,
                description=f"FX spread fee ({fee_bps} bps, {conv_ref})",
            )
        )

    sell_tx = await post_double_entry_transaction(
        session,
        tx_type=TransactionType.FX_SELL,
        status=TransactionStatus.SUCCEEDED,
        currency=source_wallet.currency,
        amount_minor=net_source_minor,
        fee_minor=fee_minor,
        legs=sell_legs,
        initiator_user_id=user.id,
        source_wallet_id=source_wallet.id,
        category=SpendingCategory.FX_EXCHANGE.value,
        description=f"Converted {format_minor(gross_source_minor, source_wallet.currency)} to {format_minor(target_amount_minor, dest_wallet.currency)} (@ {rate_display})",
        metadata={
            "conversion_reference": conv_ref,
            "target_currency": dest_wallet.currency,
            "target_amount_minor": target_amount_minor,
            "exchange_rate": rate_str,
            "fee_bps": fee_bps,
        },
        actor_id=user.id,
        transition_reason="FX conversion sell batch posted",
    )

    buy_tx = await post_double_entry_transaction(
        session,
        tx_type=TransactionType.FX_BUY,
        status=TransactionStatus.SUCCEEDED,
        currency=dest_wallet.currency,
        amount_minor=target_amount_minor,
        fee_minor=0,
        legs=[
            LedgerLeg(
                account_id=sys_dst[LedgerAccountType.SYSTEM_FX_LIQUIDITY].id,
                entry_type=EntryType.DEBIT,
                amount_minor=target_amount_minor,
                description=f"FX liquidity release ({conv_ref})",
            ),
            LedgerLeg(
                account_id=dst_avail.id,
                entry_type=EntryType.CREDIT,
                amount_minor=target_amount_minor,
                description=f"FX buy {format_minor(target_amount_minor, dest_wallet.currency)} from {source_wallet.currency}",
            ),
        ],
        initiator_user_id=user.id,
        destination_wallet_id=dest_wallet.id,
        related_transaction_id=sell_tx.id,
        category=SpendingCategory.FX_EXCHANGE.value,
        description=f"Received {format_minor(target_amount_minor, dest_wallet.currency)} from {source_wallet.currency} FX swap (@ {rate_display})",
        metadata={
            "conversion_reference": conv_ref,
            "source_currency": source_wallet.currency,
            "gross_source_minor": gross_source_minor,
            "exchange_rate": rate_str,
        },
        actor_id=user.id,
        transition_reason="FX conversion buy batch posted",
        outbox_spec=OutboxEventSpec(
            aggregate_type="FX_CONVERSION",
            event_type="FX_CONVERSION_COMPLETED",
            topic="nexora.events.transfers",
            partition_key=str(user.id),
            payload={
                "user_id": str(user.id),
                "conversion_reference": conv_ref,
                "source_formatted": format_minor(gross_source_minor, source_wallet.currency),
                "target_formatted": format_minor(target_amount_minor, dest_wallet.currency),
                "exchange_rate": rate_display,
            },
        ),
    )

    conv = FxConversion(
        conversion_reference=conv_ref,
        user_id=user.id,
        quote_id=locked_quote.id if locked_quote else None,
        source_wallet_id=source_wallet.id,
        destination_wallet_id=dest_wallet.id,
        source_currency=source_wallet.currency,
        target_currency=dest_wallet.currency,
        gross_source_minor=gross_source_minor,
        fee_minor=fee_minor,
        net_source_minor=net_source_minor,
        target_amount_minor=target_amount_minor,
        exchange_rate_str=rate_str,
        sell_transaction_id=sell_tx.id,
        buy_transaction_id=buy_tx.id,
        created_at=now,
    )
    session.add(conv)
    if locked_quote is not None:
        locked_quote.status = "EXECUTED"
    risk_res.assessment.transaction_id = sell_tx.id
    await session.flush()

    await record_audit_log(
        session,
        actor_user_id=user.id,
        actor_role=user.role,
        action="FX_CONVERSION_EXECUTED",
        target_type="FX_CONVERSION",
        target_id=str(conv.id),
        new_state={
            "conversion_reference": conv_ref,
            "source_currency": source_wallet.currency,
            "target_currency": dest_wallet.currency,
            "gross_source_minor": gross_source_minor,
            "target_amount_minor": target_amount_minor,
        },
    )

    response_body = {
        "conversion_id": str(conv.id),
        "conversion_reference": conv_ref,
        "source_currency": source_wallet.currency,
        "target_currency": dest_wallet.currency,
        "gross_source_minor": gross_source_minor,
        "gross_source_formatted": format_minor(gross_source_minor, source_wallet.currency),
        "fee_minor": fee_minor,
        "fee_formatted": format_minor(fee_minor, source_wallet.currency),
        "net_source_minor": net_source_minor,
        "net_source_formatted": format_minor(net_source_minor, source_wallet.currency),
        "target_amount_minor": target_amount_minor,
        "target_amount_formatted": format_minor(target_amount_minor, dest_wallet.currency),
        "exchange_rate": rate_str,
        "sell_transaction_id": str(sell_tx.id),
        "sell_transaction_reference": sell_tx.reference,
        "buy_transaction_id": str(buy_tx.id),
        "buy_transaction_reference": buy_tx.reference,
        "status": "SUCCEEDED",
        "created_at": now.isoformat(),
        "idempotent_replay": False,
    }
    await complete_idempotency(
        session,
        record_id=idem.record.id,
        resource_id=conv.id,
        status_code=201,
        response_body=response_body,
    )
    return 201, response_body
