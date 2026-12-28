from datetime import UTC, datetime
from typing import Any

from sqlalchemy.dialects.postgresql import insert as pg_insert

from nexora.core.database import get_session_factory
from nexora.core.metrics import WORKER_HEARTBEAT_TIMESTAMP
from nexora.modules.outbox.models import WorkerHeartbeat


async def record_worker_heartbeat(
    worker_name: str,
    *,
    status: str = "HEALTHY",
    processed_delta: int = 0,
    queue_depth: int = 0,
    last_error: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> None:
    """Persist durable background-worker liveness and queue telemetry to PostgreSQL & Prometheus."""
    now = datetime.now(UTC)
    clean_err = last_error[:500] if last_error else None
    meta = metadata or {}
    factory = get_session_factory()
    async with factory() as session:
        stmt = (
            pg_insert(WorkerHeartbeat)
            .values(
                worker_name=worker_name,
                status=status,
                last_heartbeat_at=now,
                last_success_at=now if status == "HEALTHY" else None,
                last_error=clean_err,
                processed_count=max(0, processed_delta),
                queue_depth=max(0, queue_depth),
                metadata_json=meta,
                updated_at=now,
            )
            .on_conflict_do_update(
                index_elements=["worker_name"],
                set_={
                    "status": status,
                    "last_heartbeat_at": now,
                    "last_success_at": (
                        now if status == "HEALTHY" else WorkerHeartbeat.last_success_at
                    ),
                    "last_error": clean_err,
                    "processed_count": WorkerHeartbeat.processed_count + max(0, processed_delta),
                    "queue_depth": max(0, queue_depth),
                    "metadata_json": meta,
                    "updated_at": now,
                },
            )
        )
        await session.execute(stmt)
        await session.commit()
    WORKER_HEARTBEAT_TIMESTAMP.labels(worker_name=worker_name).set(now.timestamp())
