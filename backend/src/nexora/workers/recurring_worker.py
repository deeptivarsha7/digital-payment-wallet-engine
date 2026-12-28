"""Dedicated worker executing due recurring payments with PostgreSQL SAVEPOINT isolation."""

import asyncio
import logging
import sys
from contextlib import suppress

import nexora.models  # noqa: F401
from nexora.core.config import get_settings
from nexora.core.database import dispose_database, get_engine
from nexora.core.logging import configure_logging
from nexora.modules.outbox.heartbeats import record_worker_heartbeat
from nexora.modules.recurring.router import process_due_recurring_payments

logger = logging.getLogger("nexora.worker.recurring")


async def run_recurring_worker() -> None:
    settings = get_settings()
    configure_logging(debug=settings.debug)
    get_engine()
    logger.info("Recurring payments worker started")
    try:
        while True:
            try:
                cnt = await process_due_recurring_payments()
                with suppress(Exception):
                    await record_worker_heartbeat("recurring_worker", status="HEALTHY", processed_delta=int(cnt or 0))
            except Exception as exc:
                logger.warning("Recurring worker iteration failed: %s", exc)
                with suppress(Exception):
                    await record_worker_heartbeat("recurring_worker", status="DEGRADED", last_error=str(exc))
            await asyncio.sleep(settings.recurring_poll_interval_seconds)
    finally:
        await dispose_database()


def main() -> None:
    try:
        asyncio.run(run_recurring_worker())
    except KeyboardInterrupt:
        sys.exit(0)


if __name__ == "__main__":
    main()
