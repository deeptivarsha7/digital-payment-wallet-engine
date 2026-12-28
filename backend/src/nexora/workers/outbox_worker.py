"""Dedicated transactional outbox publisher worker."""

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
from nexora.modules.outbox.worker import flush_outbox_batch, outbox_dispatcher

logger = logging.getLogger("nexora.worker.outbox")


async def run_outbox_worker() -> None:
    settings = get_settings()
    configure_logging(debug=settings.debug)
    get_engine()
    await rate_limiter.init_redis()
    await outbox_dispatcher.start()
    logger.info("Outbox worker started (kafka_enabled=%s)", settings.kafka_enabled)
    try:
        while True:
            try:
                res = await flush_outbox_batch(limit=50)
                with suppress(Exception):
                    await record_worker_heartbeat(
                        "outbox_worker",
                        status="HEALTHY",
                        processed_delta=int(res.get("published", 0)) if isinstance(res, dict) else 0,
                        metadata={"kafka_enabled": settings.kafka_enabled},
                    )
            except Exception as exc:
                logger.warning("Outbox batch iteration failed: %s", exc)
                with suppress(Exception):
                    await record_worker_heartbeat("outbox_worker", status="DEGRADED", last_error=str(exc))
            await asyncio.sleep(settings.outbox_poll_interval_seconds)
    finally:
        await outbox_dispatcher.stop()
        await rate_limiter.close()
        await dispose_database()


def main() -> None:
    try:
        asyncio.run(run_outbox_worker())
    except KeyboardInterrupt:
        sys.exit(0)


if __name__ == "__main__":
    main()
