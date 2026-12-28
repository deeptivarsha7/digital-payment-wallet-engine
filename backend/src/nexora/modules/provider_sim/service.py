import json
import logging
import secrets
import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.enums import (
    EntryType,
    HoldStatus,
    LedgerAccountType,
    ProviderSimMode,
    TransactionStatus,
    TransactionType,
)
from nexora.core.exceptions import (
    AuthenticationError,
    ConflictError,
    LedgerInvariantError,
    NotFoundError,
    StateTransitionError,
    ValidationError,
)
from nexora.core.metrics import WEBHOOK_EVENTS_TOTAL, WEBHOOK_KEY_SLOT_TOTAL
from nexora.core.money import format_minor
from nexora.core.security import (
    sign_webhook_payload,
    verify_webhook_signature,
    verify_webhook_signature_with_key_slot,
)
from nexora.modules.ledger.models import LedgerTransaction
from nexora.modules.ledger.service import (
    LedgerLeg,
    OutboxEventSpec,
    ensure_system_accounts,
    get_wallet_accounts,
    post_double_entry_transaction,
    transition_transaction_status,
)
from nexora.modules.provider_sim.base import (
    PaymentProviderAdapter,
    ProviderOperationRegistration,
    ProviderStatusSnapshot,
)
from nexora.modules.provider_sim.models import ProviderTransaction, WebhookEvent
from nexora.modules.wallet.models import TransactionHold

logger = logging.getLogger("nexora.provider_sim")


class WebhookPayloadSchema(BaseModel):
    provider_event_id: str = Field(min_length=4, max_length=128)
    provider_reference: str = Field(min_length=4, max_length=128)
    event_type: Literal["FUNDING_SUCCEEDED", "FUNDING_FAILED", "WITHDRAWAL_SUCCEEDED", "WITHDRAWAL_FAILED"]
    operation_type: Literal["FUNDING", "WITHDRAWAL"]
    amount_minor: int = Field(gt=0, le=100_000_000_000_000)
    currency: str = Field(min_length=3, max_length=3)
    status: Literal["SUCCEEDED", "FAILED"]
    provider_name: str = Field(default="NEXAPAY_SIM_GATEWAY", min_length=2, max_length=48)
    failure_reason: str | None = Field(default=None, max_length=255)


def generate_provider_ref(prefix: str = "PRV") -> str:
    return f"{prefix}-{datetime.now(UTC).strftime('%Y%m%d%H%M%S')}-{secrets.token_hex(4).upper()}"


async def register_provider_operation(
    session: AsyncSession,
    *,
    provider_reference: str,
    operation_type: str,
    internal_transaction_id: uuid.UUID,
    amount_minor: int,
    currency: str,
    sim_mode: ProviderSimMode,
) -> ProviderTransaction:
    """Record the operation on the simulated external payment provider ledger."""
    now = datetime.now(UTC)
    provider_status = "PENDING"
    failure_reason = None
    settled_at = None

    if sim_mode in (ProviderSimMode.SUCCESS, ProviderSimMode.DUPLICATE_WEBHOOK):
        provider_status = "SUCCEEDED"
        settled_at = now
    elif sim_mode == ProviderSimMode.FAIL:
        provider_status = "FAILED"
        failure_reason = "SIMULATED_BANK_DECLINE"
    elif sim_mode == ProviderSimMode.UNKNOWN:
        # Simulates classic provider-succeeded-but-client-timed-out discrepancy!
        provider_status = "SUCCEEDED"
        settled_at = now
    elif sim_mode == ProviderSimMode.TIMEOUT:
        provider_status = "PENDING"
        failure_reason = "SIMULATED_GATEWAY_TIMEOUT"
    elif sim_mode == ProviderSimMode.UNAVAILABLE:
        provider_status = "UNKNOWN"
        failure_reason = "SIMULATED_PROVIDER_503"

    ptx = ProviderTransaction(
        provider_reference=provider_reference,
        operation_type=operation_type,
        internal_transaction_id=internal_transaction_id,
        amount_minor=amount_minor,
        currency=currency,
        status=provider_status,
        sim_mode=sim_mode.value,
        failure_reason=failure_reason,
        settled_at=settled_at,
    )
    session.add(ptx)
    await session.flush()
    return ptx


def build_signed_webhook(
    *,
    provider_event_id: str,
    provider_reference: str,
    event_type: str,
    operation_type: str,
    amount_minor: int,
    currency: str,
    status: str,
    failure_reason: str | None = None,
) -> tuple[bytes, dict[str, str]]:
    payload = {
        "provider_event_id": provider_event_id,
        "provider_reference": provider_reference,
        "event_type": event_type,
        "operation_type": operation_type,
        "amount_minor": amount_minor,
        "currency": currency,
        "status": status,
        "failure_reason": failure_reason,
        "occurred_at": datetime.now(UTC).isoformat(),
    }
    raw_body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    ts = str(int(datetime.now(UTC).timestamp()))
    sig = sign_webhook_payload(raw_body, ts)
    headers = {
        "X-Nexora-Timestamp": ts,
        "X-Nexora-Signature": sig,
    }
    return raw_body, headers


async def process_verified_provider_webhook(
    session: AsyncSession,
    *,
    raw_body: bytes,
    timestamp_header: str | None,
    signature_header: str | None,
) -> dict[str, Any]:
    """Verify HMAC signature, enforce strict payload schema, deduplicate provider_event_id, and settle safely."""
    key_slot = verify_webhook_signature_with_key_slot(raw_body, timestamp_header, signature_header)
    WEBHOOK_KEY_SLOT_TOTAL.labels(key_slot=key_slot).inc()
    if key_slot == "PREVIOUS":
        logger.warning("Provider webhook verified using PREVIOUS rotated webhook secret fallback.")
    try:
        raw_payload = json.loads(raw_body.decode("utf-8"))
        validated = WebhookPayloadSchema.model_validate(raw_payload)
    except (UnicodeDecodeError, json.JSONDecodeError, PydanticValidationError) as exc:
        WEBHOOK_EVENTS_TOTAL.labels(status="REJECTED_SCHEMA", operation_type="UNKNOWN").inc()
        raise ValidationError("INVALID_WEBHOOK_PAYLOAD", "Webhook payload failed strict schema validation.") from exc

    payload = raw_payload
    provider_event_id = validated.provider_event_id
    provider_reference = validated.provider_reference
    event_type = validated.event_type
    payload_op_type = validated.operation_type
    provider_name = validated.provider_name
    reported_status = validated.status
    failure_reason = validated.failure_reason

    now = datetime.now(UTC)
    wh_id = uuid.uuid4()
    ins = (
        pg_insert(WebhookEvent)
        .values(
            id=wh_id,
            provider_name=provider_name,
            provider_event_id=provider_event_id,
            provider_reference=provider_reference,
            event_type=event_type,
            operation_type=payload_op_type,
            payload=payload,
            signature_verified=True,
            processing_status="RECEIVED",
            delivery_attempts=1,
            received_at=now,
        )
        .on_conflict_do_nothing(index_elements=["provider_name", "provider_event_id"])
        .returning(WebhookEvent.id)
    )
    inserted = (await session.execute(ins)).scalar_one_or_none()
    if inserted is None:
        existing_wh_res = await session.execute(
            select(WebhookEvent)
            .where(
                WebhookEvent.provider_name == provider_name,
                WebhookEvent.provider_event_id == provider_event_id,
            )
            .with_for_update()
        )
        existing_wh = existing_wh_res.scalar_one_or_none()
        if existing_wh is not None:
            existing_wh.delivery_attempts += 1
        WEBHOOK_EVENTS_TOTAL.labels(status="DUPLICATE_IGNORED", operation_type=payload_op_type or "UNKNOWN").inc()
        return {
            "status": "DUPLICATE_IGNORED",
            "provider_event_id": provider_event_id,
            "provider_reference": provider_reference,
            "key_slot": key_slot,
        }

    wh_row = await session.get(WebhookEvent, inserted)
    if wh_row is None:
        raise LedgerInvariantError("Webhook event row could not be loaded after reservation.")

    tx_res = await session.execute(
        select(LedgerTransaction)
        .where(LedgerTransaction.external_reference == provider_reference)
        .with_for_update()
    )
    tx = tx_res.scalar_one_or_none()
    if tx is None:
        wh_row.processing_status = "FAILED"
        wh_row.error_message = "Internal transaction not found for provider_reference"
        wh_row.last_error_at = now
        wh_row.processed_at = now
        await session.commit()
        WEBHOOK_EVENTS_TOTAL.labels(status="FAILED_TX_NOT_FOUND", operation_type=payload_op_type or "UNKNOWN").inc()
        raise NotFoundError("TRANSACTION_NOT_FOUND", "No matching internal transaction for webhook.")

    if payload_op_type and payload_op_type != tx.tx_type:
        wh_row.processing_status = "REJECTED_OPERATION_MISMATCH"
        wh_row.error_message = (
            f"Webhook operation_type mismatch: payload={payload_op_type}, expected={tx.tx_type}"
        )
        wh_row.last_error_at = now
        wh_row.processed_at = now
        await session.flush()
        return {
            "status": "REJECTED_OPERATION_MISMATCH",
            "provider_event_id": provider_event_id,
            "transaction_id": str(tx.id),
            "error": wh_row.error_message,
        }

    payload_amt = payload.get("amount_minor")
    payload_curr = str(payload.get("currency", "")).upper()
    if (
        isinstance(payload_amt, bool)
        or not isinstance(payload_amt, int)
        or payload_amt != tx.amount_minor
        or payload_curr != tx.currency
    ):
        wh_row.processing_status = "REJECTED_AMOUNT_MISMATCH"
        wh_row.error_message = (
            f"Webhook amount/currency mismatch: payload=({payload_amt}, {payload_curr}) "
            f"expected=({tx.amount_minor}, {tx.currency})"
        )
        wh_row.last_error_at = now
        wh_row.processed_at = now
        await session.flush()
        return {
            "status": "REJECTED_AMOUNT_MISMATCH",
            "provider_event_id": provider_event_id,
            "transaction_id": str(tx.id),
            "error": wh_row.error_message,
        }

    ptx_res = await session.execute(
        select(ProviderTransaction).where(ProviderTransaction.provider_reference == provider_reference)
    )
    ptx = ptx_res.scalar_one_or_none()
    if ptx is not None and reported_status in ("SUCCEEDED", "FAILED"):
        ptx.status = reported_status
        ptx.failure_reason = failure_reason
        if reported_status == "SUCCEEDED":
            ptx.settled_at = now

    try:
        if tx.tx_type == TransactionType.FUNDING.value:
            await _handle_funding_webhook(session, tx=tx, reported_status=reported_status, reason=failure_reason)
        elif tx.tx_type == TransactionType.WITHDRAWAL.value:
            await _handle_withdrawal_webhook(session, tx=tx, reported_status=reported_status, reason=failure_reason)
        else:
            raise ConflictError("UNSUPPORTED_WEBHOOK_TX_TYPE", f"Unsupported webhook tx type {tx.tx_type}.")
    except StateTransitionError as exc:
        wh_row.processing_status = "REJECTED_TRANSITION"
        wh_row.error_message = exc.message
        wh_row.last_error_at = datetime.now(UTC)
        wh_row.processed_at = datetime.now(UTC)
        await session.flush()
        return {
            "status": "REJECTED_OUT_OF_ORDER_TRANSITION",
            "provider_event_id": provider_event_id,
            "transaction_id": str(tx.id),
            "current_transaction_status": tx.status,
            "error": exc.message,
        }

    wh_row.processing_status = "PROCESSED"
    wh_row.processed_at = datetime.now(UTC)
    await session.flush()
    WEBHOOK_EVENTS_TOTAL.labels(status="PROCESSED", operation_type=payload_op_type or "UNKNOWN").inc()
    return {
        "status": "PROCESSED",
        "provider_event_id": provider_event_id,
        "transaction_id": str(tx.id),
        "transaction_status": tx.status,
        "key_slot": key_slot,
    }


async def _handle_funding_webhook(
    session: AsyncSession,
    *,
    tx: LedgerTransaction,
    reported_status: str,
    reason: str | None,
) -> None:
    if reported_status == "SUCCEEDED":
        if tx.status == TransactionStatus.SUCCEEDED.value:
            return
        if tx.status not in (
            TransactionStatus.PENDING.value,
            TransactionStatus.PROCESSING.value,
            TransactionStatus.UNKNOWN.value,
        ):
            raise StateTransitionError(tx.status, TransactionStatus.SUCCEEDED.value)

        sys_accounts = await ensure_system_accounts(session, tx.currency, shard_key=tx.destination_wallet_id)
        if tx.destination_wallet_id is None:
            raise LedgerInvariantError("Funding transaction missing destination_wallet_id.")
        dest_avail, _ = await get_wallet_accounts(session, tx.destination_wallet_id)
        ext_funding = sys_accounts[LedgerAccountType.SYSTEM_EXTERNAL_FUNDING]

        await post_double_entry_transaction(
            session,
            tx_type=TransactionType.FUNDING,
            status=TransactionStatus.SUCCEEDED,
            currency=tx.currency,
            amount_minor=tx.amount_minor,
            legs=[
                LedgerLeg(
                    account_id=ext_funding.id,
                    entry_type=EntryType.DEBIT,
                    amount_minor=tx.amount_minor,
                    description=f"Provider funding clearing {tx.external_reference}",
                ),
                LedgerLeg(
                    account_id=dest_avail.id,
                    entry_type=EntryType.CREDIT,
                    amount_minor=tx.amount_minor,
                    description=f"Wallet funded via {tx.external_reference}",
                ),
            ],
            initiator_user_id=tx.initiator_user_id,
            destination_wallet_id=tx.destination_wallet_id,
            existing_transaction=tx,
            transition_reason="Provider webhook confirmed funding success",
            outbox_spec=OutboxEventSpec(
                aggregate_type="FUNDING",
                event_type="FUNDING_COMPLETED",
                topic="nexora.events.funding",
                partition_key=str(tx.destination_wallet_id),
                payload={
                    "user_id": str(tx.initiator_user_id),
                    "wallet_id": str(tx.destination_wallet_id),
                    "amount_formatted": format_minor(tx.amount_minor, tx.currency),
                    "provider_reference": tx.external_reference,
                },
            ),
        )
    elif reported_status == "FAILED":
        await transition_transaction_status(
            session,
            transaction=tx,
            to_status=TransactionStatus.FAILED,
            reason=reason or "Provider funding failed",
        )


async def _handle_withdrawal_webhook(
    session: AsyncSession,
    *,
    tx: LedgerTransaction,
    reported_status: str,
    reason: str | None,
) -> None:
    hold_res = await session.execute(
        select(TransactionHold)
        .where(TransactionHold.transaction_id == tx.id)
        .with_for_update()
    )
    hold = hold_res.scalar_one_or_none()
    if hold is None:
        raise NotFoundError("WITHDRAWAL_HOLD_NOT_FOUND", "Withdrawal hold record not found.")

    if tx.source_wallet_id is None:
        raise LedgerInvariantError("Withdrawal transaction missing source_wallet_id.")
    src_avail, src_held = await get_wallet_accounts(session, tx.source_wallet_id)

    if reported_status == "SUCCEEDED":
        if tx.status == TransactionStatus.SUCCEEDED.value:
            return
        if tx.status not in (
            TransactionStatus.PENDING.value,
            TransactionStatus.PROCESSING.value,
            TransactionStatus.UNKNOWN.value,
        ):
            raise StateTransitionError(tx.status, TransactionStatus.SUCCEEDED.value)

        sys_accounts = await ensure_system_accounts(session, tx.currency, shard_key=tx.source_wallet_id)
        ext_withdrawal = sys_accounts[LedgerAccountType.SYSTEM_EXTERNAL_WITHDRAWAL]

        await post_double_entry_transaction(
            session,
            tx_type=TransactionType.WITHDRAWAL,
            status=TransactionStatus.SUCCEEDED,
            currency=tx.currency,
            amount_minor=tx.amount_minor,
            legs=[
                LedgerLeg(
                    account_id=src_held.id,
                    entry_type=EntryType.DEBIT,
                    amount_minor=tx.amount_minor,
                    description=f"Capture held funds for withdrawal {tx.external_reference}",
                ),
                LedgerLeg(
                    account_id=ext_withdrawal.id,
                    entry_type=EntryType.CREDIT,
                    amount_minor=tx.amount_minor,
                    description=f"Bank payout settled {tx.external_reference}",
                ),
            ],
            initiator_user_id=tx.initiator_user_id,
            source_wallet_id=tx.source_wallet_id,
            existing_transaction=tx,
            transition_reason="Bank withdrawal confirmed by provider webhook",
            outbox_spec=OutboxEventSpec(
                aggregate_type="WITHDRAWAL",
                event_type="WITHDRAWAL_COMPLETED",
                topic="nexora.events.withdrawals",
                partition_key=str(tx.source_wallet_id),
                payload={
                    "user_id": str(tx.initiator_user_id),
                    "wallet_id": str(tx.source_wallet_id),
                    "amount_formatted": format_minor(tx.amount_minor, tx.currency),
                    "provider_reference": tx.external_reference,
                },
            ),
        )
        hold.status = HoldStatus.CAPTURED.value
        hold.updated_at = datetime.now(UTC)
    elif reported_status == "FAILED":
        if tx.status == TransactionStatus.FAILED.value:
            return
        if tx.status not in (
            TransactionStatus.PENDING.value,
            TransactionStatus.PROCESSING.value,
            TransactionStatus.UNKNOWN.value,
        ):
            raise StateTransitionError(tx.status, TransactionStatus.FAILED.value)

        await post_double_entry_transaction(
            session,
            tx_type=TransactionType.WITHDRAWAL,
            status=TransactionStatus.FAILED,
            currency=tx.currency,
            amount_minor=tx.amount_minor,
            legs=[
                LedgerLeg(
                    account_id=src_held.id,
                    entry_type=EntryType.DEBIT,
                    amount_minor=tx.amount_minor,
                    description=f"Release failed withdrawal hold {tx.external_reference}",
                ),
                LedgerLeg(
                    account_id=src_avail.id,
                    entry_type=EntryType.CREDIT,
                    amount_minor=tx.amount_minor,
                    description=f"Funds restored after withdrawal failure {tx.external_reference}",
                ),
            ],
            initiator_user_id=tx.initiator_user_id,
            source_wallet_id=tx.source_wallet_id,
            existing_transaction=tx,
            transition_reason=reason or "Provider withdrawal failed; hold released",
            outbox_spec=OutboxEventSpec(
                aggregate_type="WITHDRAWAL",
                event_type="WITHDRAWAL_FAILED",
                topic="nexora.events.withdrawals",
                partition_key=str(tx.source_wallet_id),
                payload={
                    "user_id": str(tx.initiator_user_id),
                    "wallet_id": str(tx.source_wallet_id),
                    "amount_formatted": format_minor(tx.amount_minor, tx.currency),
                    "provider_reference": tx.external_reference,
                    "reason": reason or "Bank declined payout",
                },
            ),
        )
        hold.status = HoldStatus.RELEASED.value
        hold.updated_at = datetime.now(UTC)


class SimulatorProviderAdapter:
    """Built-in simulator implementing PaymentProviderAdapter (no real banking network calls)."""

    provider_name: str = "SIMULATOR"

    async def register_operation(
        self,
        session: AsyncSession,
        *,
        provider_reference: str,
        operation_type: str,
        internal_transaction_id: uuid.UUID,
        amount_minor: int,
        currency: str,
        sim_mode: ProviderSimMode,
    ) -> ProviderOperationRegistration:
        ptx = await register_provider_operation(
            session,
            provider_reference=provider_reference,
            operation_type=operation_type,
            internal_transaction_id=internal_transaction_id,
            amount_minor=amount_minor,
            currency=currency,
            sim_mode=sim_mode,
        )
        return ProviderOperationRegistration(
            provider_name=self.provider_name,
            provider_reference=ptx.provider_reference,
            provider_status=ptx.status,
            failure_reason=ptx.failure_reason,
        )

    async def fetch_status(
        self,
        session: AsyncSession,
        *,
        provider_reference: str,
    ) -> ProviderStatusSnapshot | None:
        ptx = (
            await session.execute(
                select(ProviderTransaction).where(ProviderTransaction.provider_reference == provider_reference)
            )
        ).scalar_one_or_none()
        if ptx is None:
            return None
        return ProviderStatusSnapshot(
            provider_name=self.provider_name,
            provider_reference=ptx.provider_reference,
            operation_type=ptx.operation_type,
            internal_transaction_id=ptx.internal_transaction_id,
            status=ptx.status,
            amount_minor=ptx.amount_minor,
            currency=ptx.currency,
        )

    def verify_signature(self, raw_body: bytes, signature_header: str) -> bool:
        ts, _, sig = signature_header.partition(":")
        if not ts or not sig:
            return False
        try:
            verify_webhook_signature(raw_body, ts, sig)
            return True
        except AuthenticationError:
            return False

    def sign_payload(self, payload: dict[str, Any]) -> tuple[bytes, str]:
        raw_body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        ts = str(int(datetime.now(UTC).timestamp()))
        return raw_body, sign_webhook_payload(raw_body, ts)


apply_provider_funding_settlement = _handle_funding_webhook
apply_provider_withdrawal_settlement = _handle_withdrawal_webhook

_simulator_adapter = SimulatorProviderAdapter()


def get_provider_adapter() -> PaymentProviderAdapter:
    return _simulator_adapter
