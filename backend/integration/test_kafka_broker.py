"""Real Apache Kafka / Redpanda integration test executed in CI with a live broker."""

import json
import uuid
from datetime import UTC, datetime

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from nexora.core.config import get_settings
from nexora.core.database import get_session_factory
from nexora.modules.outbox import worker as outbox_mod
from nexora.modules.outbox.models import OutboxEvent, ProcessedEvent
from nexora.modules.outbox.worker import OutboxDispatcher, flush_outbox_batch, handle_event_idempotently
from tests.conftest import register_and_login


@pytest.mark.asyncio
async def test_outbox_publishes_to_real_kafka_and_consumer_deduplicates(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
):
    from aiokafka import AIOKafkaConsumer

    monkeypatch.setenv("KAFKA_ENABLED", "true")
    get_settings.cache_clear()

    reg = await register_and_login(
        client,
        email="kafka.e2e@nexora.dev",
        phone="+919850000101",
        full_name="Kafka E2E User",
    )
    uid = reg["user"]["id"]
    topic = f"nexora.events.ci.{uuid.uuid4().hex[:8]}"
    ev_id = uuid.uuid4()

    factory = get_session_factory()
    async with factory() as db:
        db.add(
            OutboxEvent(
                id=ev_id,
                aggregate_type="TRANSFER",
                aggregate_id=str(ev_id),
                event_type="FUNDING_COMPLETED",
                topic=topic,
                partition_key=uid,
                payload={
                    "user_id": uid,
                    "reference": "FND-KAFKA-CI",
                    "amount_formatted": "INR 100.00",
                    "occurred_at": datetime.now(UTC).isoformat(),
                },
            )
        )
        await db.commit()

    dispatcher = OutboxDispatcher()
    await dispatcher.start()
    try:
        monkeypatch.setattr(outbox_mod, "outbox_dispatcher", dispatcher)
        stats = await flush_outbox_batch(limit=25)
        assert stats["published"] >= 1

        consumer = AIOKafkaConsumer(
            topic,
            bootstrap_servers=get_settings().kafka_bootstrap_servers,
            auto_offset_reset="earliest",
            group_id=f"ci-group-{uuid.uuid4().hex[:6]}",
            consumer_timeout_ms=5000,
        )
        await consumer.start()
        try:
            records = await consumer.getmany(timeout_ms=5000, max_records=10)
            messages = [msg for batch in records.values() for msg in batch]
            assert len(messages) >= 1
            decoded = json.loads(messages[0].value.decode("utf-8"))
            assert decoded["event_id"] == str(ev_id)

            async with factory() as db:
                first = await handle_event_idempotently(
                    db,
                    event_id=uuid.UUID(decoded["event_id"]),
                    event_type=decoded["event_type"],
                    payload=decoded["payload"],
                    consumer_group="ci_notification_group",
                )
                second = await handle_event_idempotently(
                    db,
                    event_id=uuid.UUID(decoded["event_id"]),
                    event_type=decoded["event_type"],
                    payload=decoded["payload"],
                    consumer_group="ci_notification_group",
                )
                await db.commit()
                assert first is True
                assert second is False

                proc = (
                    await db.execute(select(ProcessedEvent).where(ProcessedEvent.event_id == ev_id))
                ).scalar_one_or_none()
                assert proc is not None
        finally:
            await consumer.stop()
    finally:
        await dispatcher.stop()
        get_settings.cache_clear()
