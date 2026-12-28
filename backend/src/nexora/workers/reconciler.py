"""Standalone reconciliation, UNKNOWN recovery, and idempotency retention maintenance worker."""

import argparse
import asyncio
import json
import logging
import sys
from contextlib import suppress

import nexora.models  # noqa: F401 - register ORM metadata
from nexora.core.config import get_settings
from nexora.core.database import dispose_database, get_session_factory
from nexora.core.logging import configure_logging
from nexora.core.rate_limit import rate_limiter
from nexora.modules.idempotency.service import purge_expired_idempotency_records
from nexora.modules.outbox.heartbeats import record_worker_heartbeat
from nexora.modules.outbox.worker import flush_outbox_batch, outbox_dispatcher
from nexora.modules.provider_sim.jobs import process_due_scheduled_jobs
from nexora.modules.reconciliation.service import (
    recover_stuck_unknown_transactions,
    run_reconciliation,
)

logger = logging.getLogger("nexora.worker.reconciler")


async def run_maintenance_cycle(
    window_hours: int | None = None,
    *,
    flush_outbox: bool = False,
) -> dict:
    """
    Execute stuck UNKNOWN recovery, windowed reconciliation, and idempotency expiry cleanup.
    Outbox flushing is handled by dedicated `nexora.workers.outbox_worker` unless explicitly enabled.
    """
    settings = get_settings()
    effective_window = settings.reconciliation_window_hours if window_hours is None else window_hours
    factory = get_session_factory()
    async with factory() as session:
        unknown_recovery = await recover_stuck_unknown_transactions(session, older_than_minutes=5)
        recon_report = await run_reconciliation(
            session, triggered_by_user_id=None, window_hours=effective_window
        )
        purged_idempotency = await purge_expired_idempotency_records(session)
        await session.commit()

    scheduled_jobs = await process_due_scheduled_jobs(limit=25)
    published_outbox = await flush_outbox_batch(limit=100) if flush_outbox else {"skipped": True}
    summary = {
        "unknown_recovery": unknown_recovery,
        "reconciliation": recon_report,
        "purged_expired_idempotency_keys": purged_idempotency,
        "scheduled_jobs": scheduled_jobs,
        "flushed_outbox_events": published_outbox,
    }
    logger.info("Completed scheduled maintenance cycle", extra={"extra_fields": summary})
    return summary


async def _main_async(
    once: bool,
    interval: int,
    strict: bool,
    window_hours: int | None,
    full_history: bool,
    flush_outbox: bool,
) -> int:
    settings = get_settings()
    configure_logging(debug=settings.debug)
    await rate_limiter.init_redis()
    if flush_outbox:
        await outbox_dispatcher.start()
    target_window = None if full_history else window_hours
    try:
        while True:
            summary = await run_maintenance_cycle(
                window_hours=target_window if not full_history else None,
                flush_outbox=flush_outbox,
            )
            with suppress(Exception):
                await record_worker_heartbeat(
                    "reconciler",
                    status="HEALTHY",
                    processed_delta=int(summary["reconciliation"].get("total_checked", 0)),
                    metadata={"open_discrepancies": summary["reconciliation"].get("open_discrepancies", 0)},
                )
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
        if flush_outbox:
            await outbox_dispatcher.stop()
        await rate_limiter.close()
        await dispose_database()


def main() -> None:
    settings = get_settings()
    parser = argparse.ArgumentParser(description="NexaPay standalone reconciliation & maintenance worker.")
    parser.add_argument("--once", action="store_true", help="Run a single reconciliation/cleanup cycle and exit.")
    parser.add_argument("--strict", action="store_true", help="Exit with code 2 in --once mode if discrepancies exist.")
    parser.add_argument("--interval", type=int, default=3600, help="Seconds between scheduled daemon runs.")
    parser.add_argument("--window-hours", type=int, default=settings.reconciliation_window_hours, help="Time window for incremental reconciliation.")
    parser.add_argument("--full-history", action="store_true", help="Scan full transaction history ignoring window-hours.")
    parser.add_argument("--flush-outbox", action="store_true", help="Also flush outbox events using the configured broker.")
    args = parser.parse_args()
    sys.exit(
        asyncio.run(
            _main_async(
                once=args.once,
                interval=args.interval,
                strict=args.strict,
                window_hours=args.window_hours,
                full_history=args.full_history,
                flush_outbox=args.flush_outbox,
            )
        )
    )


if __name__ == "__main__":
    main()
