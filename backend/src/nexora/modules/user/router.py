import uuid

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.database import get_db
from nexora.core.exceptions import NotFoundError
from nexora.core.rate_limit import rate_limiter
from nexora.modules.auth.dependencies import AuthContext, get_current_auth
from nexora.modules.auth.models import UserCredential, UserSession
from nexora.modules.user.models import User
from nexora.modules.user.resolver import assign_custom_pay_handle, mask_email, mask_phone

users_router = APIRouter(prefix="/users", tags=["Users"])
security_router = APIRouter(prefix="/security", tags=["Security & Sessions"])


class UpdateProfileRequest(BaseModel):
    full_name: str = Field(min_length=2, max_length=150)
    pay_handle: str | None = Field(default=None, min_length=3, max_length=40)


@users_router.get("/me")
async def get_me(
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    cred = await db.get(UserCredential, auth.user.id)
    return {
        "id": str(auth.user.id),
        "email": auth.user.email,
        "phone": auth.user.phone,
        "pay_handle": auth.user.pay_handle,
        "full_name": auth.user.full_name,
        "role": auth.user.role,
        "status": auth.user.status,
        "email_verified": auth.user.email_verified,
        "phone_verified": auth.user.phone_verified,
        "kyc_tier": auth.user.kyc_tier,
        "mfa_enabled": bool(cred and cred.mfa_enabled),
        "has_transaction_pin": bool(cred and cred.transaction_pin_hash),
        "require_pin_on_payments": bool(cred and cred.require_pin_on_payments),
        "created_at": auth.user.created_at.isoformat(),
    }


@users_router.patch("/me")
async def update_me(
    body: UpdateProfileRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    user = await db.get(User, auth.user.id)
    if user is None:
        raise NotFoundError("USER_NOT_FOUND", "User account not found.")
    user.full_name = body.full_name.strip()
    if body.pay_handle is not None and body.pay_handle.strip():
        await assign_custom_pay_handle(db, user=user, raw_handle=body.pay_handle)
    await db.commit()
    return {
        "id": str(user.id),
        "full_name": user.full_name,
        "email": user.email,
        "phone": user.phone,
        "pay_handle": user.pay_handle,
    }


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@users_router.get("/lookup")
async def lookup_recipients(
    q: str = Query(min_length=2, max_length=100),
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    """Search active users by @pay_handle, phone number, name, or email without exposing raw PII/roles."""
    await rate_limiter.check_and_increment(
        f"user:lookup:{auth.user.id}", limit=30, window_seconds=60
    )
    clean_q = q.strip().lstrip("@")
    escaped_q = _escape_like(clean_q)
    term = f"%{escaped_q}%"
    res = await db.execute(
        select(User)
        .where(
            User.id != auth.user.id,
            User.status == "ACTIVE",
            (func.lower(User.email) == clean_q.lower())
            | (User.phone == clean_q)
            | (User.full_name.ilike(term, escape="\\"))
            | (func.coalesce(User.pay_handle, "").ilike(term, escape="\\")),
        )
        .limit(10)
    )
    items = []
    for u in res.scalars().all():
        items.append(
            {
                "id": str(u.id),
                "full_name": u.full_name,
                "pay_handle": u.pay_handle,
                "masked_email": mask_email(u.email),
                "masked_phone": mask_phone(u.phone),
                "email_verified": u.email_verified,
                "phone_verified": u.phone_verified,
                "kyc_tier": u.kyc_tier,
            }
        )
    return {"items": items}


@security_router.get("/sessions")
async def list_active_sessions(
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    res = await db.execute(
        select(UserSession)
        .where(UserSession.user_id == auth.user.id, UserSession.is_revoked.is_(False))
        .order_by(UserSession.created_at.desc())
    )
    sessions = res.scalars().all()
    return {
        "items": [
            {
                "id": str(s.id),
                "device_name": s.device_name,
                "ip_address": s.ip_address,
                "user_agent": s.user_agent,
                "is_current": s.id == auth.session.id,
                "last_seen_at": s.last_seen_at.isoformat(),
                "created_at": s.created_at.isoformat(),
                "expires_at": s.expires_at.isoformat(),
            }
            for s in sessions
        ]
    }


@security_router.delete("/sessions/{session_id}")
async def revoke_session(
    session_id: uuid.UUID,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    sess = await db.get(UserSession, session_id)
    if sess is None or sess.user_id != auth.user.id:
        raise NotFoundError("SESSION_NOT_FOUND", "Session not found.")
    sess.is_revoked = True
    sess.revoked_reason = "REVOKED_BY_USER"
    await db.commit()
    return {"status": "revoked", "session_id": str(session_id)}


@security_router.post("/sessions/revoke-others")
async def revoke_other_sessions(
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    await db.execute(
        update(UserSession)
        .where(
            UserSession.user_id == auth.user.id,
            UserSession.id != auth.session.id,
            UserSession.is_revoked.is_(False),
        )
        .values(is_revoked=True, revoked_reason="REVOKED_OTHER_DEVICES")
    )
    await db.commit()
    return {"status": "other_sessions_revoked"}
