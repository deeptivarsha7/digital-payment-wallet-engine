import asyncio
import json
import logging
import random
import time
import uuid
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from sqlalchemy import CursorResult, delete, func, select, update
from sqlalchemy import event as sa_event
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.config import get_settings
from nexora.core.database import get_session_factory
from nexora.core.enums import OutboxStatus
from nexora.core.metrics import (
    OUTBOX_OLDEST_PENDING_AGE_SECONDS,
    OUTBOX_PENDING_EVENTS,
    OUTBOX_POISON_EVENTS,
)
from nexora.modules.notification.models import Notification
from nexora.modules.notification.router import ws_hub
from nexora.modules.outbox.models import OutboxEvent, ProcessedEvent

logger = logging.getLogger("nexora.outbox")
_LAST_OUTBOX_PURGE_MONO = 0.0


@dataclass(frozen=True)
class ClaimedOutboxEvent:
    id: uuid.UUID
    aggregate_type: str
    aggregate_id: str
    event_type: str
    event_version: int
    topic: str
    partition_key: str
    payload: dict[str, Any]
    retry_count: int
    created_at: datetime | None = None


def build_outbox_kafka_envelope(event: OutboxEvent | ClaimedOutboxEvent) -> dict[str, Any]:
    """Build standardized Kafka JSON envelope with occurred_at, schema_version, and data/payload fields."""
    created_at = getattr(event, "created_at", None)
    occurred_at = created_at.isoformat() if isinstance(created_at, datetime) else datetime.now(UTC).isoformat()
    version = getattr(event, "event_version", 1)
    corr_id = event.payload.get("request_id") if isinstance(event.payload, dict) else None
    return {
        "event_id": str(event.id),
        "event_version": version,
        "schema_version": version,
        "occurred_at": occurred_at,
        "correlation_id": corr_id,
        "event_type": event.event_type,
        "aggregate_type": event.aggregate_type,
        "aggregate_id": event.aggregate_id,
        "data": event.payload,
        "payload": event.payload,
    }


class OutboxDispatcher:
    """Publishes committed outbox events to Kafka (if enabled) or local consumer bus."""

    def __init__(self) -> None:
        self._kafka_producer: Any = None
        self.simulate_kafka_outage: bool = False

    async def start(self) -> None:
        settings = get_settings()
        if not settings.kafka_enabled:
            return
        try:
            from aiokafka import AIOKafkaProducer

            producer = AIOKafkaProducer(
                bootstrap_servers=settings.kafka_bootstrap_servers,
                acks="all",
                request_timeout_ms=3000,
            )
            await producer.start()
            self._kafka_producer = producer
            logger.info("Connected to Apache Kafka producer")
        except Exception as exc:
            logger.warning("Kafka unavailable on startup; outbox will retain events or use fallback: %s", exc)
            self._kafka_producer = None

    async def stop(self) -> None:
        if self._kafka_producer is not None:
            await self._kafka_producer.stop()
            self._kafka_producer = None

    async def _deliver_to_broker(self, event: OutboxEvent | ClaimedOutboxEvent) -> str:
        settings = get_settings()
        if self.simulate_kafka_outage:
            raise ConnectionError("Simulated Kafka broker outage active")

        if settings.kafka_enabled:
            if self._kafka_producer is None:
                await self.start()
            if self._kafka_producer is None:
                raise ConnectionError("Kafka broker unreachable")
            value = json.dumps(build_outbox_kafka_envelope(event), default=str).encode("utf-8")
            await self._kafka_producer.send_and_wait(
                event.topic,
                value=value,
                key=event.partition_key.encode("utf-8"),
            )
            return "KAFKA"

        return "LOCAL_EVENT_BUS"


outbox_dispatcher = OutboxDispatcher()


def _register_ws_post_commit_hook(
    session: AsyncSession,
    items: list[tuple[str, dict[str, Any]]],
) -> None:
    """Defer WebSocket pushes until SQLAlchemy commits; discard them on rollback."""
    if not items:
        return
    queued: list[tuple[str, dict[str, Any]]] = session.info.setdefault("_pending_ws_notifications", [])
    queued.extend(items)
    if session.info.get("_ws_after_commit_hook_registered"):
        return
    session.info["_ws_after_commit_hook_registered"] = True

    @sa_event.listens_for(session.sync_session, "after_commit")
    def _on_after_commit(_sync_session: Any) -> None:
        batch = session.info.pop("_pending_ws_notifications", [])
        session.info.pop("_ws_after_commit_hook_registered", None)
        for uid, ws_msg in batch:
            with suppress(RuntimeError):
                asyncio.create_task(ws_hub.push_to_user(uid, ws_msg))

    @sa_event.listens_for(session.sync_session, "after_rollback")
    def _on_after_rollback(_sync_session: Any) -> None:
        session.info.pop("_pending_ws_notifications", None)
        session.info.pop("_ws_after_commit_hook_registered", None)


async def handle_event_idempotently(
    session: AsyncSession,
    *,
    event_id: uuid.UUID,
    event_type: str,
    payload: dict[str, Any],
    consumer_group: str = "notification_consumer",
    pending_ws_out: list[tuple[str, dict[str, Any]]] | None = None,
) -> bool:
    """
    Idempotent consumer handler: deduplicates via PostgreSQL UNIQUE(event_id, consumer_group)
    before creating user notifications or side-effects. Returns True if newly processed.
    """
    ins = (
        pg_insert(ProcessedEvent)
        .values(
            id=uuid.uuid4(),
            event_id=event_id,
            consumer_group=consumer_group,
            processed_at=datetime.now(UTC),
        )
        .on_conflict_do_nothing(index_elements=["event_id", "consumer_group"])
        .returning(ProcessedEvent.id)
    )
    inserted = (await session.execute(ins)).scalar_one_or_none()
    if inserted is None:
        return False

    notifications_to_emit: list[tuple[str, str, str, str, str]] = []
    amt = payload.get("amount_formatted", "")
    ref = payload.get("reference", "")

    if event_type == "TRANSFER_COMPLETED":
        if payload.get("sender_user_id"):
            notifications_to_emit.append(
                (
                    payload["sender_user_id"],
                    "Transfer Sent",
                    f"Sent {amt} to {payload.get('recipient_name', 'recipient')} ({ref}).",
                    "TRANSACTION",
                    "INFO",
                )
            )
        if payload.get("recipient_user_id"):
            notifications_to_emit.append(
                (
                    payload["recipient_user_id"],
                    "Money Received",
                    f"Received {amt} from {payload.get('sender_name', 'sender')} ({ref}).",
                    "TRANSACTION",
                    "SUCCESS",
                )
            )
    elif event_type == "FUNDING_COMPLETED" and payload.get("user_id"):
        notifications_to_emit.append(
            (
                payload["user_id"],
                "Wallet Funded",
                f"Added {amt} to your wallet ({ref}).",
                "FUNDING",
                "SUCCESS",
            )
        )
    elif event_type == "WITHDRAWAL_COMPLETED" and payload.get("user_id"):
        notifications_to_emit.append(
            (
                payload["user_id"],
                "Withdrawal Settled",
                f"Bank withdrawal of {amt} completed ({ref}).",
                "WITHDRAWAL",
                "SUCCESS",
            )
        )
    elif event_type == "WITHDRAWAL_FAILED" and payload.get("user_id"):
        notifications_to_emit.append(
            (
                payload["user_id"],
                "Withdrawal Failed — Funds Restored",
                f"Withdrawal of {amt} failed ({payload.get('reason', '')}). Held balance was released.",
                "WITHDRAWAL",
                "WARNING",
            )
        )
    elif event_type == "MERCHANT_PAYMENT_COMPLETED":
        if payload.get("payer_user_id"):
            notifications_to_emit.append(
                (
                    payload["payer_user_id"],
                    "Merchant Payment Completed",
                    f"Paid {amt} to {payload.get('merchant_name', 'merchant')} ({ref}).",
                    "MERCHANT",
                    "INFO",
                )
            )
        if payload.get("merchant_owner_user_id"):
            notifications_to_emit.append(
                (
                    payload["merchant_owner_user_id"],
                    "Merchant Payment Received",
                    f"Received {amt} payment ({ref}).",
                    "MERCHANT",
                    "SUCCESS",
                )
            )
    elif event_type == "REFUND_COMPLETED":
        if payload.get("payer_user_id"):
            notifications_to_emit.append(
                (
                    payload["payer_user_id"],
                    "Refund Credited",
                    f"Refund of {amt} credited to your wallet ({payload.get('refund_reference', ref)}).",
                    "REFUND",
                    "SUCCESS",
                )
            )
    elif event_type == "PAYMENT_REQUEST_CREATED" and payload.get("payer_user_id"):
        notifications_to_emit.append(
            (
                payload["payer_user_id"],
                "Payment Request Received",
                f"{payload.get('requester_name', 'User')} requested {amt}.",
                "PAYMENT_REQUEST",
                "INFO",
            )
        )
    elif event_type == "FX_CONVERSION_COMPLETED" and payload.get("user_id"):
        notifications_to_emit.append(
            (
                payload["user_id"],
                "Currency Exchange Settled",
                f"Converted {payload.get('source_formatted', '')} to {payload.get('target_formatted', '')} ({payload.get('conversion_reference', '')}).",
                "FX",
                "SUCCESS",
            )
        )
    elif event_type == "DISPUTE_RAISED" and payload.get("user_id"):
        notifications_to_emit.append(
            (
                payload["user_id"],
                "Dispute Submitted",
                f"Dispute {ref} opened for review ({payload.get('reason_code', '')}).",
                "DISPUTE",
                "WARNING",
            )
        )

    created_ws_items: list[tuple[str, dict[str, Any]]] = []
    for uid_str, title, message, category, severity in notifications_to_emit:
        notif = Notification(
            user_id=uuid.UUID(uid_str),
            event_id=event_id,
            title=title,
            message=message,
            category=category,
            severity=severity,
            metadata_json=payload,
        )
        session.add(notif)
        await session.flush()
        ws_payload = {
            "type": "NOTIFICATION",
            "id": str(notif.id),
            "title": title,
            "message": message,
            "category": category,
            "severity": severity,
            "created_at": notif.created_at.isoformat(),
        }
        created_ws_items.append((uid_str, ws_payload))

    if pending_ws_out is not None:
        pending_ws_out.extend(created_ws_items)
    else:
        _register_ws_post_commit_hook(session, created_ws_items)
    return True


async def flush_outbox_batch(limit: int = 50, worker_id: str | None = None) -> dict[str, int]:
    """
    Claim pending/retrying outbox events with FOR UPDATE SKIP LOCKED + lease,
    commit the claim to release all DB locks before performing broker network I/O,
    and finalize results in a second short transaction.
    """
    settings = get_settings()
    factory = get_session_factory()
    now = datetime.now(UTC)
    claim_owner = worker_id or f"worker-{uuid.uuid4().hex[:12]}"
    lease_until = now + timedelta(seconds=settings.outbox_lease_seconds)

    claimed: list[ClaimedOutboxEvent] = []
    recovered_leases = 0

    # Phase 1: Short transaction to recover expired leases and claim a batch via SKIP LOCKED
    async with factory() as session:
        lease_recovery = await session.execute(
            update(OutboxEvent)
            .where(
                OutboxEvent.status == OutboxStatus.PROCESSING.value,
                OutboxEvent.lease_expires_at.is_not(None),
                OutboxEvent.lease_expires_at < now,
            )
            .values(
                status=OutboxStatus.RETRYING.value,
                locked_by=None,
                lease_expires_at=None,
                next_retry_at=now,
                last_error="Worker claim lease expired prior to publish acknowledgement",
            )
        )
        recovered_leases = int(cast(CursorResult[Any], lease_recovery).rowcount or 0)

        res = await session.execute(
            select(OutboxEvent)
            .where(
                OutboxEvent.status.in_([OutboxStatus.PENDING.value, OutboxStatus.RETRYING.value]),
                OutboxEvent.next_retry_at <= now,
            )
            .order_by(OutboxEvent.created_at.asc())
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        rows = res.scalars().all()
        for ev in rows:
            ev.status = OutboxStatus.PROCESSING.value
            ev.locked_by = claim_owner
            ev.lease_expires_at = lease_until
            claimed.append(
                ClaimedOutboxEvent(
                    id=ev.id,
                    aggregate_type=ev.aggregate_type,
                    aggregate_id=ev.aggregate_id,
                    event_type=ev.event_type,
                    event_version=ev.event_version,
                    topic=ev.topic,
                    partition_key=ev.partition_key,
                    payload=dict(ev.payload),
                    retry_count=ev.retry_count,
                    created_at=ev.created_at,
                )
            )
        await session.commit()

    # Phase 2: Deliver outside any database transaction or row lock (with lease renewal on slow batches)
    outcomes: list[tuple[ClaimedOutboxEvent, str | None, str | None]] = []
    last_lease_renew = datetime.now(UTC)
    renew_threshold_sec = max(1.0, settings.outbox_lease_seconds * 0.5)
    for idx, item in enumerate(claimed):
        if (datetime.now(UTC) - last_lease_renew).total_seconds() >= renew_threshold_sec:
            remaining_ids = [rem.id for rem in claimed[idx:]]
            async with factory() as renew_session:
                new_expiry = datetime.now(UTC) + timedelta(seconds=settings.outbox_lease_seconds)
                await renew_session.execute(
                    update(OutboxEvent)
                    .where(
                        OutboxEvent.id.in_(remaining_ids),
                        OutboxEvent.locked_by == claim_owner,
                        OutboxEvent.status == OutboxStatus.PROCESSING.value,
                    )
                    .values(lease_expires_at=new_expiry)
                )
                await renew_session.commit()
            last_lease_renew = datetime.now(UTC)

        try:
            deliv_channel = await outbox_dispatcher._deliver_to_broker(item)
            outcomes.append((item, deliv_channel, None))
        except Exception as exc:
            outcomes.append((item, None, str(exc)[:480]))

    published_count = 0
    failed_count = 0
    poison_count = 0
    pending_ws_pushes: list[tuple[str, dict[str, Any]]] = []

    # Phase 3: Finalize statuses in a second short transaction
    async with factory() as session:
        fin_now = datetime.now(UTC)
        for item, fin_channel, err_msg in outcomes:
            ev_row = await session.get(OutboxEvent, item.id)
            if ev_row is None or ev_row.locked_by != claim_owner:
                continue
            if fin_channel is not None:
                if fin_channel == "LOCAL_EVENT_BUS":
                    await handle_event_idempotently(
                        session,
                        event_id=item.id,
                        event_type=item.event_type,
                        payload=item.payload,
                        pending_ws_out=pending_ws_pushes,
                    )
                ev_row.status = OutboxStatus.PUBLISHED.value
                ev_row.delivery_channel = fin_channel
                ev_row.published_at = fin_now
                ev_row.last_error = None
                ev_row.locked_by = None
                ev_row.lease_expires_at = None
                published_count += 1
            else:
                ev_row.retry_count += 1
                ev_row.last_error = err_msg
                ev_row.locked_by = None
                ev_row.lease_expires_at = None
                if ev_row.retry_count >= settings.outbox_max_retries:
                    ev_row.status = OutboxStatus.POISON.value
                    poison_count += 1
                else:
                    ev_row.status = OutboxStatus.RETRYING.value
                    backoff_sec = min(60, 2**ev_row.retry_count)
                    ev_row.next_retry_at = fin_now + timedelta(seconds=backoff_sec)
                    failed_count += 1

        pending_gauge = (
            await session.execute(
                select(func.count(OutboxEvent.id)).where(
                    OutboxEvent.status.in_(
                        [OutboxStatus.PENDING.value, OutboxStatus.RETRYING.value, OutboxStatus.PROCESSING.value]
                    )
                )
            )
        ).scalar_one()
        poison_gauge = (
            await session.execute(
                select(func.count(OutboxEvent.id)).where(OutboxEvent.status == OutboxStatus.POISON.value)
            )
        ).scalar_one()
        oldest_pending_created = (
            await session.execute(
                select(func.min(OutboxEvent.created_at)).where(
                    OutboxEvent.status.in_(
                        [OutboxStatus.PENDING.value, OutboxStatus.RETRYING.value, OutboxStatus.PROCESSING.value]
                    )
                )
            )
        ).scalar_one_or_none()
        OUTBOX_PENDING_EVENTS.set(int(pending_gauge))
        OUTBOX_POISON_EVENTS.set(int(poison_gauge))
        OUTBOX_OLDEST_PENDING_AGE_SECONDS.set(
            max(0.0, (fin_now - oldest_pending_created).total_seconds()) if oldest_pending_created else 0.0
        )
        await session.commit()

    # Push live notifications only after PostgreSQL commit succeeds
    for uid_str, ws_payload in pending_ws_pushes:
        await ws_hub.push_to_user(uid_str, ws_payload)

    global _LAST_OUTBOX_PURGE_MONO
    mono_now = time.monotonic()
    if mono_now - _LAST_OUTBOX_PURGE_MONO >= 3600.0:
        _LAST_OUTBOX_PURGE_MONO = mono_now
        with suppress(Exception):
            await purge_expired_outbox_records()

    return {
        "published": published_count,
        "retried": failed_count,
        "poisoned": poison_count,
        "recovered_leases": recovered_leases,
    }


async def purge_expired_outbox_records(*, retention_days: int = 30) -> int:
    """Purge old published outbox events and processed consumer dedup rows."""
    factory = get_session_factory()
    cutoff = datetime.now(UTC) - timedelta(days=retention_days)
    async with factory() as session:
        res1 = cast(
            CursorResult[Any],
            await session.execute(
                delete(OutboxEvent).where(
                    OutboxEvent.status == OutboxStatus.PUBLISHED.value,
                    OutboxEvent.published_at.is_not(None),
                    OutboxEvent.published_at < cutoff,
                )
            ),
        )
        res2 = cast(
            CursorResult[Any],
            await session.execute(
                delete(ProcessedEvent).where(ProcessedEvent.processed_at < cutoff)
            ),
        )
        await session.commit()
        return int(res1.rowcount or 0) + int(res2.rowcount or 0)


KAFKA_EVENT_TOPICS = (
    "nexora.events.transfers",
    "nexora.events.funding",
    "nexora.events.withdrawals",
    "nexora.events.merchants",
    "nexora.events.refunds",
    "nexora.events.notifications",
    "nexora.events.disputes",
)


async def run_kafka_consumer_loop() -> None:
    """Supervised Kafka consumer loop with exponential backoff and post-commit WS fan-out."""
    settings = get_settings()
    if not settings.kafka_enabled:
        return
    try:
        from aiokafka import AIOKafkaConsumer
    except ImportError:
        return

    factory = get_session_factory()
    attempt = 0

    while True:
        consumer = AIOKafkaConsumer(
            *KAFKA_EVENT_TOPICS,
            bootstrap_servers=settings.kafka_bootstrap_servers,
            group_id="nexora-notification-consumers",
            auto_offset_reset="earliest",
            enable_auto_commit=False,
        )
        try:
            await consumer.start()
            attempt = 0
            async for msg in consumer:
                try:
                    raw = msg.value.decode("utf-8") if msg.value is not None else ""
                    data = json.loads(raw)
                    event_id = uuid.UUID(str(data["event_id"]))
                    event_type = str(data["event_type"])
                    payload = data.get("payload", {})
                    if not isinstance(payload, dict):
                        raise ValueError("Kafka payload must be a JSON object")
                except (UnicodeDecodeError, json.JSONDecodeError, KeyError, ValueError, TypeError) as exc:
                    logger.error(
                        "Skipping malformed Kafka event on topic=%s partition=%s offset=%s: %s",
                        getattr(msg, "topic", "-"),
                        getattr(msg, "partition", "-"),
                        getattr(msg, "offset", "-"),
                        exc,
                    )
                    await consumer.commit()
                    continue

                pending_ws: list[tuple[str, dict[str, Any]]] = []
                async with factory() as session:
                    await handle_event_idempotently(
                        session,
                        event_id=event_id,
                        event_type=event_type,
                        payload=payload,
                        pending_ws_out=pending_ws,
                    )
                    await session.commit()
                for uid_str, ws_payload in pending_ws:
                    await ws_hub.push_to_user(uid_str, ws_payload)
                await consumer.commit()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            attempt += 1
            delay = min(30.0, 1.0 * (2 ** min(attempt, 5))) + random.uniform(0.0, 0.5)
            logger.warning("Kafka consumer loop interrupted (attempt %s): %s; retrying in %.1fs", attempt, exc, delay)
            await asyncio.sleep(delay)
        finally:
            with suppress(Exception):
                await consumer.stop()
