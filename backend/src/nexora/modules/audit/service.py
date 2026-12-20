import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.logging import request_id_ctx
from nexora.modules.audit.models import AuditLog


async def record_audit_log(
    session: AsyncSession,
    *,
    actor_user_id: uuid.UUID | None,
    actor_role: str | None,
    action: str,
    target_type: str,
    target_id: str,
    reason: str | None = None,
    previous_state: dict[str, Any] | None = None,
    new_state: dict[str, Any] | None = None,
    ip_address: str | None = None,
) -> AuditLog:
    """Append an immutable security/administrative audit entry within the active DB transaction."""
    entry = AuditLog(
        actor_user_id=actor_user_id,
        actor_role=actor_role,
        action=action,
        target_type=target_type,
        target_id=target_id,
        reason=reason,
        previous_state=previous_state,
        new_state=new_state,
        request_id=request_id_ctx.get("-"),
        ip_address=ip_address,
    )
    session.add(entry)
    await session.flush()
    return entry
