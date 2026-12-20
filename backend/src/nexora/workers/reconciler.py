"""Standalone reconciliation, outbox flush, and idempotency retention worker.

Usage:
    python -m nexora.workers.reconciler --once
    python -m nexora.workers.reconciler --once --strict
    python -m nexora.workers.reconciler --interval 3600
"""

import argparse
import asyncio
import json
import logging
import sys

import nexora.models  # noqa: F401 - register ORM metadata
from nexora.core.config import get_settings
from nexora.core.database import dispose_database, get_session_factory
from nexora.core.logging import configure_logging
from nexora.modules.idempotency.service import purge_expired_idempotency_records
from nexora.modules.outbox.worker import flush_outbox_batch
from nexora.modules.reconciliation.service import (
    recover_stuck_unknown_transactions,
    run_reconciliation,
)

logger = logging.getLogger("nexora.worker.reconciler")


async def run_maintenance_cycle(window_hours: int | None = None) -> dict:
    """Execute stuck UNKNOWN recovery, windowed reconciliation, idempotency expiry cleanup, and outbox flush."""
    factory = get_session_factory()
    async with factory() as session:
        unknown_recovery = await recover_stuck_unknown_transactions(session, older_than_minutes=5)
        recon_report = await run_reconciliation(
            session, triggered_by_user_id=None, window_hours=window_hours
        )
        purged_idempotency = await purge_expired_idempotency_records(session)
        await session.commit()

    published_outbox = await flush_outbox_batch(limit=100)
    summary = {
        "unknown_recovery": unknown_recovery,
        "reconciliation": recon_report,
        "purged_expired_idempotency_keys": purged_idempotency,
        "flushed_outbox_events": published_outbox,
    }
    logger.info("Completed scheduled maintenance cycle", extra={"extra_fields": summary})
    return summary


async def _main_async(once: bool, interval: int, strict: bool) -> int:
    settings = get_settings()
    configure_logging(debug=settings.debug)
    try:
        while True:
            summary = await run_maintenance_cycle()
            print(json.dumps(summary, default=str))
            if once:
                recon = summary["reconciliation"]
                has_discrepancy = (
                    recon.get("open_discrepancies", 0) > 0
                    or not recon.get("ledger_integrity", {}).get("is_healthy", False)
                )
                return 2 if (strict and has_discrepancy) else 0
            await asyncio.sleep(interval)
    finally:
        await dispose_database()


def main() -> None:
    parser = argparse.ArgumentParser(description="NexaPay standalone reconciliation & maintenance worker.")
    parser.add_argument("--once", action="store_true", help="Run a single reconciliation/cleanup cycle and exit.")
    parser.add_argument("--strict", action="store_true", help="Exit with code 2 in --once mode if discrepancies exist.")
    parser.add_argument("--interval", type=int, default=3600, help="Seconds between scheduled daemon runs.")
    args = parser.parse_args()
    sys.exit(asyncio.run(_main_async(once=args.once, interval=args.interval, strict=args.strict)))


if __name__ == "__main__":
    main()
