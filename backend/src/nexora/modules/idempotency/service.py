import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from sqlalchemy import CursorResult, delete, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.config import get_settings
from nexora.core.enums import IdempotencyStatus
from nexora.core.exceptions import ConflictError, ValidationError
from nexora.core.metrics import IDEMPOTENCY_HITS_TOTAL
from nexora.modules.idempotency.models import IdempotencyRecord


def compute_request_hash(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass
class IdempotencyAcquisition:
    is_new: bool
    record: IdempotencyRecord
    replay_status_code: int | None = None
    replay_body: dict[str, Any] | None = None


async def acquire_idempotency(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    operation: str,
    idempotency_key: str,
    payload: dict[str, Any],
    operation_category: str = "FINANCIAL",
    ttl_hours: int | None = None,
) -> IdempotencyAcquisition:
    """
    Claim an idempotency scope atomically in PostgreSQL or return an existing completed replay.
    Financial idempotency keys are retained for 90 days by default (never expired in-progress).
    """
    clean_key = (idempotency_key or "").strip()
    if not clean_key or len(clean_key) > 128:
        raise ValidationError(
            "INVALID_IDEMPOTENCY_KEY",
            "Header 'Idempotency-Key' is required (1-128 characters).",
        )

    settings = get_settings()
    cat = operation_category.upper() if operation_category.upper() in ("FINANCIAL", "STANDARD") else "FINANCIAL"
    if ttl_hours is not None:
        retention = timedelta(hours=ttl_hours)
    elif cat == "FINANCIAL":
        retention = timedelta(days=settings.financial_idempotency_retention_days)
    else:
        retention = timedelta(hours=settings.standard_idempotency_retention_hours)

    req_hash = compute_request_hash(payload)
    now = datetime.now(UTC)
    expires_at = now + retention
    new_id = uuid.uuid4()

    stmt = (
        pg_insert(IdempotencyRecord)
        .values(
            id=new_id,
            user_id=user_id,
            operation=operation,
            operation_category=cat,
            idempotency_key=clean_key,
            request_hash=req_hash,
            status=IdempotencyStatus.IN_PROGRESS.value,
            created_at=now,
            updated_at=now,
            expires_at=expires_at,
        )
        .on_conflict_do_nothing(index_elements=["user_id", "operation", "idempotency_key"])
        .returning(IdempotencyRecord.id)
    )
    res = await session.execute(stmt)
    inserted_id = res.scalar_one_or_none()

    if inserted_id is not None:
        rec = await session.get(IdempotencyRecord, inserted_id)
        if rec is None:
            raise ConflictError("IDEMPOTENCY_CONFLICT", "Idempotency record could not be loaded.")
        return IdempotencyAcquisition(is_new=True, record=rec)

    existing_res = await session.execute(
        select(IdempotencyRecord)
        .where(
            IdempotencyRecord.user_id == user_id,
            IdempotencyRecord.operation == operation,
            IdempotencyRecord.idempotency_key == clean_key,
        )
        .with_for_update()
    )
    existing = existing_res.scalar_one()

    if existing.request_hash != req_hash:
        raise ValidationError(
            "IDEMPOTENCY_PAYLOAD_MISMATCH",
            "Idempotency key was already used with a different request payload.",
            details={"operation": operation, "idempotency_key": clean_key},
        )

    if existing.status == IdempotencyStatus.COMPLETED.value and existing.response_body is not None:
        IDEMPOTENCY_HITS_TOTAL.labels(operation=operation).inc()
        return IdempotencyAcquisition(
            is_new=False,
            record=existing,
            replay_status_code=existing.response_status_code or 200,
            replay_body=existing.response_body,
        )

    if existing.status == IdempotencyStatus.IN_PROGRESS.value:
        raise ConflictError(
            "IDEMPOTENCY_IN_PROGRESS",
            "A request with this idempotency key is currently being processed.",
            details={"operation": operation, "idempotency_key": clean_key},
        )

    # Previous attempt failed cleanly; allow re-execution by updating status to IN_PROGRESS
    existing.status = IdempotencyStatus.IN_PROGRESS.value
    existing.updated_at = now
    existing.expires_at = expires_at
    await session.flush()
    return IdempotencyAcquisition(is_new=True, record=existing)


async def complete_idempotency(
    session: AsyncSession,
    *,
    record_id: uuid.UUID,
    resource_id: uuid.UUID | None,
    status_code: int,
    response_body: dict[str, Any],
) -> None:
    """Persist completed idempotency result inside the same DB transaction."""
    await session.execute(
        update(IdempotencyRecord)
        .where(IdempotencyRecord.id == record_id)
        .values(
            status=IdempotencyStatus.COMPLETED.value,
            resource_id=resource_id,
            response_status_code=status_code,
            response_body=response_body,
            updated_at=datetime.now(UTC),
        )
    )
    await session.flush()


async def purge_expired_idempotency_records(session: AsyncSession) -> int:
    """Delete expired completed/failed idempotency keys without touching active or in-progress rows."""
    now = datetime.now(UTC)
    res = await session.execute(
        delete(IdempotencyRecord).where(
            IdempotencyRecord.status.in_(
                [IdempotencyStatus.COMPLETED.value, IdempotencyStatus.FAILED.value]
            ),
            IdempotencyRecord.expires_at < now,
        )
    )
    await session.flush()
    return int(cast(CursorResult[Any], res).rowcount or 0)
