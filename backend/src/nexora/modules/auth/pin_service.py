import uuid
from datetime import UTC, datetime, timedelta

from fastapi import Depends, Header
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.database import get_session_factory
from nexora.core.exceptions import AuthenticationError, AuthorizationError, RiskRejectedError, ValidationError
from nexora.core.security import hash_password, verify_password
from nexora.modules.audit.service import record_audit_log
from nexora.modules.auth.dependencies import AuthContext, get_current_auth
from nexora.modules.auth.models import UserCredential
from nexora.modules.notification.models import Notification

_TRIVIAL_PINS = frozenset(
    {
        "0000", "1111", "2222", "3333", "4444", "5555", "6666", "7777", "8888", "9999",
        "1234", "4321", "123456", "654321", "000000", "111111", "1212", "121212",
    }
)
MAX_PIN_ATTEMPTS = 5
PIN_LOCK_MINUTES = 15


def validate_pin_format(pin: str) -> str:
    cleaned = pin.strip()
    if not cleaned.isdigit() or not (4 <= len(cleaned) <= 6):
        raise ValidationError("INVALID_PIN_FORMAT", "Transaction PIN must be 4 to 6 numeric digits.")
    if cleaned in _TRIVIAL_PINS:
        raise ValidationError("WEAK_TRANSACTION_PIN", "Choose a stronger Transaction PIN (avoid sequences like 1234).")
    return cleaned


async def verify_transaction_pin_for_user(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    user_role: str,
    raw_pin: str,
    ip_address: str | None = None,
) -> bool:
    """Verify wallet Transaction PIN with rate-limited failed-attempt lockout persisted cleanly."""
    cred = await session.get(UserCredential, user_id)
    if cred is None or not cred.transaction_pin_hash:
        raise ValidationError("PIN_NOT_SET", "Transaction PIN is not configured yet.")

    now = datetime.now(UTC)
    if cred.pin_locked_until is not None and cred.pin_locked_until > now:
        raise AuthorizationError(
            "TRANSACTION_PIN_LOCKED",
            "Transaction PIN is temporarily locked after repeated incorrect attempts.",
            details={"locked_until": cred.pin_locked_until.isoformat()},
        )
    if cred.pin_locked_until is not None and cred.pin_locked_until <= now:
        cred.pin_locked_until = None
        cred.pin_failed_attempts = 0

    if not verify_password(raw_pin.strip(), cred.transaction_pin_hash):
        cred.pin_failed_attempts += 1
        if cred.pin_failed_attempts >= MAX_PIN_ATTEMPTS:
            cred.pin_locked_until = now + timedelta(minutes=PIN_LOCK_MINUTES)
            session.add(
                Notification(
                    user_id=user_id,
                    title="Security Alert: Transaction PIN Locked",
                    message=(
                        f"Your Transaction PIN was locked for {PIN_LOCK_MINUTES} minutes after "
                        f"{MAX_PIN_ATTEMPTS} invalid attempts."
                    ),
                    category="SECURITY",
                    severity="ALERT",
                )
            )
            await record_audit_log(
                session,
                actor_user_id=user_id,
                actor_role=user_role,
                action="TRANSACTION_PIN_LOCKED",
                target_type="USER",
                target_id=str(user_id),
                ip_address=ip_address,
            )
        await session.commit()
        return False

    if cred.pin_failed_attempts > 0 or cred.pin_locked_until is not None:
        cred.pin_failed_attempts = 0
        cred.pin_locked_until = None
        await session.flush()
    return True


async def set_user_transaction_pin(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    user_role: str,
    new_pin: str,
    enable_for_payments: bool,
    ip_address: str | None = None,
) -> None:
    validated = validate_pin_format(new_pin)
    cred = await session.get(UserCredential, user_id)
    if cred is None:
        raise AuthenticationError("CREDENTIAL_NOT_FOUND", "User credentials not found.")
    cred.transaction_pin_hash = hash_password(validated)
    cred.pin_failed_attempts = 0
    cred.pin_locked_until = None
    cred.require_pin_on_payments = enable_for_payments
    await record_audit_log(
        session,
        actor_user_id=user_id,
        actor_role=user_role,
        action="TRANSACTION_PIN_CONFIGURED",
        target_type="USER",
        target_id=str(user_id),
        new_state={"require_pin_on_payments": enable_for_payments},
        ip_address=ip_address,
    )


async def require_payment_pin_if_enabled(
    auth: AuthContext = Depends(get_current_auth),
    x_transaction_pin: str | None = Header(default=None, alias="X-Transaction-PIN"),
) -> AuthContext:
    """Enforce Wallet Transaction PIN on outgoing payment routes when enabled by the user."""
    factory = get_session_factory()
    async with factory() as db:
        cred = await db.get(UserCredential, auth.user.id)
        if cred is None or not cred.require_pin_on_payments:
            return auth
        if not cred.transaction_pin_hash:
            return auth

        now = datetime.now(UTC)
        if cred.pin_locked_until is not None and cred.pin_locked_until > now:
            raise AuthorizationError(
                "TRANSACTION_PIN_LOCKED",
                "Transaction PIN is temporarily locked. Try again later or reset it in Security settings.",
                details={"locked_until": cred.pin_locked_until.isoformat()},
            )

        if not x_transaction_pin or not x_transaction_pin.strip():
            raise RiskRejectedError(
                code="TRANSACTION_PIN_REQUIRED",
                message="Enter your Wallet Transaction PIN to authorize this payment.",
                decision="REQUIRE_STEP_UP_AUTH",
                reason_codes=["TRANSACTION_PIN_REQUIRED"],
            )

        ok = await verify_transaction_pin_for_user(
            db,
            user_id=auth.user.id,
            user_role=auth.role.value,
            raw_pin=x_transaction_pin,
            ip_address=auth.ip_address,
        )
        if not ok:
            raise AuthenticationError("INVALID_TRANSACTION_PIN", "Incorrect Transaction PIN.")
        await db.commit()
    return auth
