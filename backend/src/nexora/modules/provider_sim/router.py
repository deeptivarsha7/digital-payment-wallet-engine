from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.config import get_settings
from nexora.core.database import get_db
from nexora.core.enums import ADMIN_ROLES
from nexora.core.exceptions import AuthorizationError
from nexora.core.rate_limit import get_client_ip, rate_limiter
from nexora.modules.auth.dependencies import AuthContext, require_roles
from nexora.modules.provider_sim.models import ProviderTransaction, WebhookEvent
from nexora.modules.provider_sim.service import process_verified_provider_webhook

router = APIRouter(tags=["Webhooks & Provider Simulator"])


@router.post("/webhooks/provider")
async def receive_provider_webhook(
    request: Request,
    x_nexora_timestamp: str | None = Header(default=None, alias="X-Nexora-Timestamp"),
    x_nexora_signature: str | None = Header(default=None, alias="X-Nexora-Signature"),
    db: AsyncSession = Depends(get_db),
):
    await rate_limiter.check_and_increment(
        f"webhook:ip:{get_client_ip(request)}", limit=300, window_seconds=60
    )
    raw_body = await request.body()
    result = await process_verified_provider_webhook(
        db,
        raw_body=raw_body,
        timestamp_header=x_nexora_timestamp,
        signature_header=x_nexora_signature,
    )
    await db.commit()
    if result.get("status") == "REJECTED_AMOUNT_MISMATCH":
        return JSONResponse(status_code=409, content=result)
    return result


@router.get("/admin/provider-simulator/records")
async def list_provider_simulator_records(
    auth: AuthContext = Depends(require_roles(*ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    if get_settings().is_non_dev:
        raise AuthorizationError(
            "SIMULATOR_DISABLED_IN_PRODUCTION",
            "Provider simulator inspection is disabled in non-development environments.",
        )
    ptx_res = await db.execute(select(ProviderTransaction).order_by(ProviderTransaction.created_at.desc()).limit(100))
    wh_res = await db.execute(select(WebhookEvent).order_by(WebhookEvent.received_at.desc()).limit(100))
    return {
        "provider_transactions": [
            {
                "id": str(p.id),
                "provider_reference": p.provider_reference,
                "operation_type": p.operation_type,
                "internal_transaction_id": str(p.internal_transaction_id) if p.internal_transaction_id else None,
                "amount_minor": p.amount_minor,
                "currency": p.currency,
                "status": p.status,
                "sim_mode": p.sim_mode,
                "failure_reason": p.failure_reason,
                "created_at": p.created_at.isoformat(),
            }
            for p in ptx_res.scalars().all()
        ],
        "webhook_events": [
            {
                "id": str(w.id),
                "provider_event_id": w.provider_event_id,
                "provider_reference": w.provider_reference,
                "event_type": w.event_type,
                "signature_verified": w.signature_verified,
                "processing_status": w.processing_status,
                "error_message": w.error_message,
                "received_at": w.received_at.isoformat(),
            }
            for w in wh_res.scalars().all()
        ],
    }
