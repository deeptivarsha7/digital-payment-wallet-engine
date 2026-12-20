import uuid

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.database import get_db
from nexora.core.exceptions import NotFoundError
from nexora.modules.auth.dependencies import AuthContext, get_current_auth
from nexora.modules.auth.models import UserCredential, UserSession
from nexora.modules.user.models import User

users_router = APIRouter(prefix="/users", tags=["Users"])
security_router = APIRouter(prefix="/security", tags=["Security & Sessions"])


class UpdateProfileRequest(BaseModel):
    full_name: str = Field(min_length=2, max_length=150)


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
        "full_name": auth.user.full_name,
        "role": auth.user.role,
        "status": auth.user.status,
        "email_verified": auth.user.email_verified,
        "phone_verified": auth.user.phone_verified,
        "mfa_enabled": bool(cred and cred.mfa_enabled),
        "created_at": auth.user.created_at.isoformat(),
    }


@users_router.patch("/me")
async def update_me(
    body: UpdateProfileRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    user = await db.get(User, auth.user.id)
    assert user is not None
    user.full_name = body.full_name.strip()
    await db.commit()
    return {"id": str(user.id), "full_name": user.full_name, "email": user.email, "phone": user.phone}


@users_router.get("/lookup")
async def lookup_recipients(
    q: str = Query(min_length=2, max_length=100),
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    """Search active users by email, phone, or name for P2P transfers (masks sensitive identifiers)."""
    term = f"%{q.strip()}%"
    res = await db.execute(
        select(User)
        .where(
            User.id != auth.user.id,
            User.status == "ACTIVE",
            (User.email.ilike(term)) | (User.full_name.ilike(term)) | (User.phone.ilike(term)),
        )
        .limit(10)
    )
    items = []
    for u in res.scalars().all():
        local, _, domain = u.email.partition("@")
        masked_email = f"{local[:2]}***@{domain}" if len(local) > 2 else f"***@{domain}"
        items.append(
            {
                "id": str(u.id),
                "full_name": u.full_name,
                "email": u.email,
                "masked_email": masked_email,
                "role": u.role,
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
