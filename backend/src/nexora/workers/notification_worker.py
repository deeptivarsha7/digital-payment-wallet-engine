"""Dedicated supervised Kafka consumer worker generating idempotent user notifications."""

import asyncio
import logging
import sys
from contextlib import suppress

import nexora.models  # noqa: F401
from nexora.core.config import get_settings
from nexora.core.database import dispose_database, get_engine
from nexora.core.logging import configure_logging
from nexora.core.rate_limit import rate_limiter
from nexora.modules.outbox.heartbeats import record_worker_heartbeat
from nexora.modules.outbox.worker import run_kafka_consumer_loop

logger = logging.getLogger("nexora.worker.notification")


async def run_notification_worker() -> None:
    settings = get_settings()
    configure_logging(debug=settings.debug)
    get_engine()
    await rate_limiter.init_redis()
    logger.info("Notification consumer worker started (kafka_enabled=%s)", settings.kafka_enabled)
    try:
        if not settings.kafka_enabled:
            while True:
                with suppress(Exception):
                    await record_worker_heartbeat(
                        "notification_worker",
                        status="IDLE",
                        metadata={"kafka_enabled": False},
                    )
                await asyncio.sleep(30.0)
        with suppress(Exception):
            await record_worker_heartbeat(
                "notification_worker",
                status="HEALTHY",
                metadata={"kafka_enabled": True},
            )
        await run_kafka_consumer_loop()
    finally:
        await rate_limiter.close()
        await dispose_database()


def main() -> None:
    try:
        asyncio.run(run_notification_worker())
    except KeyboardInterrupt:
        sys.exit(0)


if __name__ == "__main__":
    main()
