import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from fastapi import Depends, Header, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select

from nexora.core.database import get_session_factory
from nexora.core.enums import UserRole, UserStatus
from nexora.core.exceptions import AuthenticationError, AuthorizationError
from nexora.core.rate_limit import get_client_ip
from nexora.core.security import decode_access_token
from nexora.modules.auth.models import UserSession
from nexora.modules.user.models import User

bearer_scheme = HTTPBearer(auto_error=False)


@dataclass
class AuthContext:
    user: User
    session: UserSession
    role: UserRole
    ip_address: str | None = None
    step_up_verified: bool = False


async def get_current_auth(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    x_step_up_token: str | None = Header(default=None, alias="X-Step-Up-Token"),
) -> AuthContext:
    if credentials is None or not credentials.credentials:
        raise AuthenticationError("MISSING_TOKEN", "Bearer access token is required.")

    payload = decode_access_token(credentials.credentials, expected_scope="access")
    user_id = uuid.UUID(payload["sub"])
    session_id = uuid.UUID(payload["sid"])

    factory = get_session_factory()
    async with factory() as db:
        row = (
            await db.execute(
                select(User, UserSession)
                .join(UserSession, UserSession.user_id == User.id)
                .where(User.id == user_id, UserSession.id == session_id)
            )
        ).one_or_none()
        if row is None:
            raise AuthenticationError("SESSION_REVOKED", "Authenticated user or session no longer exists.")
        user, sess = row
        if user.status == UserStatus.SUSPENDED.value:
            raise AuthorizationError("ACCOUNT_SUSPENDED", "Your account has been suspended.")
        if user.status == UserStatus.LOCKED.value:
            raise AuthorizationError("ACCOUNT_LOCKED", "Your account is temporarily locked.")

        now = datetime.now(UTC)
        if sess.is_revoked or sess.user_id != user.id or sess.expires_at <= now:
            raise AuthenticationError("SESSION_REVOKED", "Session has been revoked or expired.")
        # Detach cleanly before returning connection to pool
        db.expunge(user)
        db.expunge(sess)

    step_up_ok = False
    if x_step_up_token:
        step_payload = decode_access_token(x_step_up_token, expected_scope="step_up")
        if step_payload.get("sub") != str(user.id) or step_payload.get("sid") != str(sess.id):
            raise AuthenticationError(
                "STEP_UP_SESSION_MISMATCH",
                "Step-up token does not match the current authenticated session.",
            )
        step_up_ok = True

    ip_addr = get_client_ip(request)
    return AuthContext(
        user=user,
        session=sess,
        role=UserRole(user.role),
        ip_address=ip_addr,
        step_up_verified=step_up_ok,
    )


def require_roles(*allowed_roles: UserRole) -> Callable[[AuthContext], Awaitable[AuthContext]]:
    allowed_set = frozenset(allowed_roles)

    async def _dependency(auth: AuthContext = Depends(get_current_auth)) -> AuthContext:
        if auth.role not in allowed_set:
            raise AuthorizationError(
                "INSUFFICIENT_ROLE",
                f"Role '{auth.role.value}' is not authorized for this resource.",
            )
        return auth

    return _dependency
