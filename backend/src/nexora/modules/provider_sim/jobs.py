"""Durable PostgreSQL-backed scheduled job queue replacing ephemeral in-process tasks."""

import logging
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from sqlalchemy import CursorResult, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.database import get_session_factory
from nexora.modules.provider_sim.models import ScheduledJob
from nexora.modules.provider_sim.service import build_signed_webhook, process_verified_provider_webhook

logger = logging.getLogger("nexora.scheduled_jobs")


def enqueue_scheduled_job(
    session: AsyncSession,
    *,
    job_type: str,
    aggregate_id: str,
    payload: dict[str, Any],
    delay_seconds: float = 1.5,
    max_attempts: int = 5,
) -> ScheduledJob:
    """Enqueue a durable scheduled job inside the caller's PostgreSQL transaction."""
    now = datetime.now(UTC)
    run_at = now + timedelta(seconds=delay_seconds)
    job = ScheduledJob(
        id=uuid.uuid4(),
        job_type=job_type,
        aggregate_id=aggregate_id,
        payload_json=payload,
        status="PENDING",
        attempt_count=0,
        max_attempts=max_attempts,
        run_at=run_at,
        next_attempt_at=run_at,
        created_at=now,
    )
    session.add(job)
    return job


async def _execute_job(job: ScheduledJob) -> None:
    payload = job.payload_json
    if job.job_type in ("DELAYED_FUNDING_WEBHOOK", "DELAYED_WITHDRAWAL_WEBHOOK"):
        raw_body, headers = build_signed_webhook(
            provider_event_id=f"evt-job-{job.id.hex[:12]}-{job.attempt_count + 1}",
            provider_reference=str(payload["provider_reference"]),
            event_type=str(payload["event_type"]),
            operation_type=str(payload["operation_type"]),
            amount_minor=int(payload["amount_minor"]),
            currency=str(payload["currency"]),
            status=str(payload["status"]),
        )
        factory = get_session_factory()
        async with factory() as session:
            await process_verified_provider_webhook(
                session,
                raw_body=raw_body,
                timestamp_header=headers["X-Nexora-Timestamp"],
                signature_header=headers["X-Nexora-Signature"],
            )
            await session.commit()
    else:
        raise ValueError(f"Unsupported scheduled job_type '{job.job_type}'")


async def process_due_scheduled_jobs(
    *,
    limit: int = 25,
    worker_id: str | None = None,
    lease_seconds: int = 30,
) -> dict[str, int]:
    """
    Claim due scheduled jobs with `FOR UPDATE SKIP LOCKED`, commit claim immediately,
    execute outside the claim lock, and persist completion or retry state.
    """
    factory = get_session_factory()
    now = datetime.now(UTC)
    claim_owner = worker_id or f"sched-{secrets.token_hex(6)}"
    lease_until = now + timedelta(seconds=lease_seconds)

    claimed_jobs: list[ScheduledJob] = []
    recovered = 0
    async with factory() as session:
        rec_res = await session.execute(
            update(ScheduledJob)
            .where(
                ScheduledJob.status == "PROCESSING",
                ScheduledJob.lease_expires_at.is_not(None),
                ScheduledJob.lease_expires_at < now,
            )
            .values(
                status="PENDING",
                locked_by=None,
                lease_expires_at=None,
                next_attempt_at=now,
                last_error="Worker lease expired before completion",
            )
        )
        recovered = int(cast(CursorResult[Any], rec_res).rowcount or 0)

        due_res = await session.execute(
            select(ScheduledJob)
            .where(
                ScheduledJob.status == "PENDING",
                ScheduledJob.next_attempt_at <= now,
            )
            .order_by(ScheduledJob.next_attempt_at.asc())
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        rows = due_res.scalars().all()
        for row in rows:
            row.status = "PROCESSING"
            row.locked_by = claim_owner
            row.lease_expires_at = lease_until
            claimed_jobs.append(row)
        await session.commit()

    completed = 0
    retried = 0
    failed = 0
    for job in claimed_jobs:
        err_msg: str | None = None
        try:
            await _execute_job(job)
        except Exception as exc:
            err_msg = str(exc)[:480]
            logger.warning("Scheduled job %s (%s) failed: %s", job.id, job.job_type, err_msg)

        async with factory() as session:
            db_job = await session.get(ScheduledJob, job.id)
            if db_job is None or db_job.locked_by != claim_owner:
                continue
            fin_now = datetime.now(UTC)
            db_job.locked_by = None
            db_job.lease_expires_at = None
            if err_msg is None:
                db_job.status = "COMPLETED"
                db_job.completed_at = fin_now
                db_job.last_error = None
                completed += 1
            else:
                db_job.attempt_count += 1
                db_job.last_error = err_msg
                if db_job.attempt_count >= db_job.max_attempts:
                    db_job.status = "FAILED"
                    failed += 1
                else:
                    db_job.status = "PENDING"
                    db_job.next_attempt_at = fin_now + timedelta(seconds=min(60, 2**db_job.attempt_count))
                    retried += 1
            await session.commit()

    return {"completed": completed, "retried": retried, "failed": failed, "recovered_leases": recovered}
