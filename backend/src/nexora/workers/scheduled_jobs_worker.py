"""Dedicated worker polling durable PostgreSQL `scheduled_jobs` for delayed webhooks."""

import asyncio
import logging
import sys

import nexora.models  # noqa: F401
from nexora.core.config import get_settings
from nexora.core.database import dispose_database, get_engine
from nexora.core.logging import configure_logging
from nexora.modules.provider_sim.jobs import process_due_scheduled_jobs

logger = logging.getLogger("nexora.worker.scheduled_jobs")


async def run_scheduled_jobs_worker() -> None:
    settings = get_settings()
    configure_logging(debug=settings.debug)
    get_engine()
    logger.info("Scheduled provider-jobs worker started")
    try:
        while True:
            try:
                await process_due_scheduled_jobs(limit=25)
            except Exception as exc:
                logger.warning("Scheduled jobs iteration failed: %s", exc)
            await asyncio.sleep(settings.scheduled_jobs_poll_interval_seconds)
    finally:
        await dispose_database()


def main() -> None:
    try:
        asyncio.run(run_scheduled_jobs_worker())
    except KeyboardInterrupt:
        sys.exit(0)


if __name__ == "__main__":
    main()
