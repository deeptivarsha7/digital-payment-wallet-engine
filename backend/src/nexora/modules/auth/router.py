import hmac
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Body, Depends, Request, Response
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.config import get_settings
from nexora.core.database import get_db
from nexora.core.enums import KycTier, UserRole, UserStatus
from nexora.core.exceptions import (
    AuthenticationError,
    AuthorizationError,
    ConflictError,
    ValidationError,
)
from nexora.core.rate_limit import get_client_ip, rate_limiter
from nexora.core.security import (
    create_access_token,
    decrypt_mfa_secret_with_rotation,
    encrypt_mfa_secret,
    generate_mfa_secret,
    generate_numeric_otp,
    generate_opaque_token,
    generate_recovery_codes,
    get_totp_uri,
    hash_otp,
    hash_password,
    hash_token,
    verify_dummy_password,
    verify_otp_digest,
    verify_password,
    verify_totp_code_with_step,
)
from nexora.modules.audit.service import record_audit_log
from nexora.modules.auth.dependencies import AuthContext, get_current_auth
from nexora.modules.auth.models import UserCredential, UserSession
from nexora.modules.auth.pin_service import set_user_transaction_pin, verify_transaction_pin_for_user
from nexora.modules.auth.schemas import (
    ChangePasswordRequest,
    LoginRequest,
    MfaSetupRequest,
    MfaVerifyRequest,
    PasswordResetConfirmRequest,
    PasswordResetRequest,
    RefreshRequest,
    RegisterRequest,
    SetupPinRequest,
    StepUpRequest,
    TogglePinRequirementRequest,
    VerifyOtpRequest,
)
from nexora.modules.notification.models import Notification
from nexora.modules.user.models import User
from nexora.modules.user.resolver import generate_unique_pay_handle
from nexora.modules.wallet.service import create_wallet_for_user

router = APIRouter(prefix="/auth", tags=["Authentication & Security"])

REFRESH_COOKIE_NAME = "nexora_refresh"
CSRF_COOKIE_NAME = "nexora_csrf"


def _set_auth_cookies(
    response: Response,
    *,
    refresh_token: str,
    csrf_token: str,
    settings,
) -> None:
    is_secure = settings.cookie_secure or settings.is_non_dev
    max_age = settings.refresh_token_expire_days * 86400
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=refresh_token,
        max_age=max_age,
        httponly=True,
        samesite="lax",
        secure=is_secure,
        path=f"{settings.api_v1_prefix}/auth",
    )
    response.set_cookie(
        key=CSRF_COOKIE_NAME,
        value=csrf_token,
        max_age=max_age,
        httponly=False,
        samesite="lax",
        secure=is_secure,
        path="/",
    )


def _clear_auth_cookies(response: Response, settings) -> None:
    is_secure = settings.cookie_secure or settings.is_non_dev
    response.delete_cookie(
        key=REFRESH_COOKIE_NAME,
        path=f"{settings.api_v1_prefix}/auth",
        httponly=True,
        samesite="lax",
        secure=is_secure,
    )
    response.delete_cookie(
        key=CSRF_COOKIE_NAME,
        path="/",
        httponly=False,
        samesite="lax",
        secure=is_secure,
    )


def _verify_csrf_double_submit(request: Request) -> None:
    csrf_cookie = request.cookies.get(CSRF_COOKIE_NAME)
    csrf_header = request.headers.get("X-CSRF-Token")
    if not csrf_cookie or not csrf_header or not hmac.compare_digest(csrf_cookie, csrf_header.strip()):
        raise AuthorizationError("CSRF_TOKEN_INVALID", "Missing or invalid CSRF protection token.")


def _user_summary(user: User, cred: UserCredential | None = None, *, mfa_enabled: bool = False) -> dict:
    return {
        "id": str(user.id),
        "email": user.email,
        "phone": user.phone,
        "pay_handle": user.pay_handle,
        "full_name": user.full_name,
        "role": user.role,
        "status": user.status,
        "kyc_tier": user.kyc_tier,
        "email_verified": user.email_verified,
        "phone_verified": user.phone_verified,
        "mfa_enabled": bool(cred.mfa_enabled) if cred is not None else mfa_enabled,
        "has_transaction_pin": bool(cred and cred.transaction_pin_hash),
        "require_pin_on_payments": bool(cred and cred.require_pin_on_payments),
        "created_at": user.created_at.isoformat(),
    }


async def _record_auth_failure(
    db: AsyncSession,
    *,
    user: User,
    settings,
    ip_addr: str | None,
    reason_prefix: str = "failed authentication",
) -> None:
    now = datetime.now(UTC)
    user.failed_login_attempts += 1
    if user.failed_login_attempts >= settings.max_login_attempts:
        user.status = UserStatus.LOCKED.value
        user.locked_until = now + timedelta(minutes=settings.lockout_minutes)
        await record_audit_log(
            db,
            actor_user_id=user.id,
            actor_role=user.role,
            action="ACCOUNT_LOCKOUT_TRIGGERED",
            target_type="USER",
            target_id=str(user.id),
            reason=f"Exceeded {settings.max_login_attempts} {reason_prefix} attempts",
            ip_address=ip_addr,
        )
        db.add(
            Notification(
                user_id=user.id,
                title="Security Alert: Account Locked",
                message="Multiple failed verification attempts locked your account temporarily.",
                category="SECURITY",
                severity="ALERT",
            )
        )
    await db.commit()


def _verify_mfa_second_factor(
    *,
    cred: UserCredential,
    totp_code: str | None,
    recovery_code: str | None,
) -> bool:
    if totp_code and cred.mfa_secret:
        mfa_plain, rotated_cipher = decrypt_mfa_secret_with_rotation(cred.mfa_secret)
        ok, step = verify_totp_code_with_step(mfa_plain, totp_code)
        if ok and step is not None:
            if cred.last_totp_step is not None and step <= cred.last_totp_step:
                raise AuthenticationError(
                    "TOTP_CODE_REPLAYED",
                    "This verification code has already been used; wait for the next 30-second code.",
                )
            cred.last_totp_step = step
            if rotated_cipher is not None:
                cred.mfa_secret = rotated_cipher
            return True
    if recovery_code and cred.mfa_recovery_hashes:
        clean_rec = recovery_code.strip().upper()
        for idx, h in enumerate(list(cred.mfa_recovery_hashes)):
            if verify_otp_digest(clean_rec, h, context="mfa_recovery"):
                remaining = list(cred.mfa_recovery_hashes)
                remaining.pop(idx)
                cred.mfa_recovery_hashes = remaining
                return True
    return False


@router.post("/register", status_code=201)
async def register(
    body: RegisterRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    settings = get_settings()
    ip_addr = get_client_ip(request)
    await rate_limiter.check_and_increment(
        f"auth:register:{ip_addr}", limit=settings.auth_rate_limit_per_minute
    )

    email_norm = body.email.strip().lower()
    phone_norm = body.phone.strip()

    existing = await db.execute(
        select(User).where((User.email == email_norm) | (User.phone == phone_norm))
    )
    if existing.scalars().first() is not None:
        verify_dummy_password(body.password)
        raise ConflictError("USER_ALREADY_EXISTS", "Unable to create account with provided details.")

    now = datetime.now(UTC)
    email_otp = generate_numeric_otp(6)
    phone_otp = generate_numeric_otp(6)
    generated_handle = await generate_unique_pay_handle(db, email_norm.split("@")[0])

    user = User(
        email=email_norm,
        phone=phone_norm,
        pay_handle=generated_handle,
        full_name=body.full_name.strip(),
        role=UserRole.CUSTOMER.value,
        status=UserStatus.ACTIVE.value,
        kyc_tier=KycTier.BASIC.value,
        email_verified=False,
        phone_verified=False,
    )
    db.add(user)
    await db.flush()

    cred = UserCredential(
        user_id=user.id,
        password_hash=hash_password(body.password),
        mfa_enabled=False,
        email_otp_hash=hash_otp(email_otp, context="email_otp"),
        email_otp_expires_at=now + timedelta(minutes=15),
        phone_otp_hash=hash_otp(phone_otp, context="phone_otp"),
        phone_otp_expires_at=now + timedelta(minutes=15),
    )
    db.add(cred)

    wallet = await create_wallet_for_user(
        db,
        user_id=user.id,
        currency=body.currency.upper(),
        label="Primary",
        is_default=True,
    )

    raw_refresh = generate_opaque_token(32)
    sess = UserSession(
        user_id=user.id,
        token_family_id=uuid.uuid4(),
        refresh_token_hash=hash_token(raw_refresh),
        device_name=body.device_name,
        ip_address=ip_addr,
        user_agent=request.headers.get("user-agent", "")[:300],
        expires_at=now + timedelta(days=settings.refresh_token_expire_days),
    )
    db.add(sess)
    await db.flush()

    db.add(
        Notification(
            user_id=user.id,
            title="Welcome to NexaPay",
            message=f"Your default {wallet.currency} wallet ({wallet.wallet_reference}) is active.",
            category="SECURITY",
            severity="SUCCESS",
        )
    )
    await record_audit_log(
        db,
        actor_user_id=user.id,
        actor_role=user.role,
        action="USER_REGISTERED",
        target_type="USER",
        target_id=str(user.id),
        new_state={"email": user.email, "default_wallet_id": str(wallet.id)},
        ip_address=ip_addr,
    )
    await db.commit()

    access_token = create_access_token(
        user_id=str(user.id),
        role=user.role,
        session_id=str(sess.id),
        email=user.email,
    )
    csrf_token = generate_opaque_token(24)
    _set_auth_cookies(response, refresh_token=raw_refresh, csrf_token=csrf_token, settings=settings)
    resp = {
        "user": _user_summary(user, cred),
        "default_wallet_id": str(wallet.id),
        "default_wallet_reference": wallet.wallet_reference,
        "access_token": access_token,
        "csrf_token": csrf_token,
        "token_type": "bearer",
        "expires_in": settings.access_token_expire_minutes * 60,
    }
    if settings.enable_dev_otp_echo and settings.is_dev_or_test:
        resp["dev_verification_otps"] = {"email_otp": email_otp, "phone_otp": phone_otp}
    return resp


@router.post("/login")
async def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    settings = get_settings()
    ip_addr = get_client_ip(request)
    await rate_limiter.check_and_increment(
        f"auth:login:{ip_addr}", limit=settings.auth_rate_limit_per_minute, fail_closed=True
    )

    email_norm = body.email.strip().lower()
    res = await db.execute(select(User).where(User.email == email_norm).with_for_update())
    user = res.scalar_one_or_none()
    if user is None:
        verify_dummy_password(body.password)
        raise AuthenticationError("INVALID_CREDENTIALS", "Invalid email or password.")

    now = datetime.now(UTC)
    if user.status == UserStatus.SUSPENDED.value:
        raise AuthorizationError("ACCOUNT_SUSPENDED", "Account is suspended.")
    if user.locked_until is not None and user.locked_until > now:
        raise AuthorizationError(
            "ACCOUNT_LOCKED",
            "Account temporarily locked due to repeated failed login attempts.",
            details={"locked_until": user.locked_until.isoformat()},
        )
    if user.status == UserStatus.LOCKED.value and (user.locked_until is None or user.locked_until <= now):
        user.status = UserStatus.ACTIVE.value
        user.failed_login_attempts = 0
        user.locked_until = None

    cred = await db.get(UserCredential, user.id)
    if cred is None or not verify_password(body.password, cred.password_hash):
        await _record_auth_failure(db, user=user, settings=settings, ip_addr=ip_addr, reason_prefix="login")
        raise AuthenticationError("INVALID_CREDENTIALS", "Invalid email or password.")

    if cred.mfa_enabled:
        if not body.totp_code and not body.recovery_code:
            raise AuthenticationError(
                "MFA_REQUIRED",
                "Two-factor authentication code is required.",
                details={"mfa_required": True},
            )
        try:
            mfa_ok = _verify_mfa_second_factor(
                cred=cred, totp_code=body.totp_code, recovery_code=body.recovery_code
            )
        except AuthenticationError:
            await _record_auth_failure(db, user=user, settings=settings, ip_addr=ip_addr, reason_prefix="MFA")
            raise
        if not mfa_ok:
            await _record_auth_failure(db, user=user, settings=settings, ip_addr=ip_addr, reason_prefix="MFA")
            raise AuthenticationError("INVALID_MFA_CODE", "Invalid TOTP verification code.")

    user.failed_login_attempts = 0
    user.locked_until = None

    raw_refresh = generate_opaque_token(32)
    sess = UserSession(
        user_id=user.id,
        token_family_id=uuid.uuid4(),
        refresh_token_hash=hash_token(raw_refresh),
        device_name=body.device_name,
        ip_address=ip_addr,
        user_agent=request.headers.get("user-agent", "")[:300],
        expires_at=now + timedelta(days=settings.refresh_token_expire_days),
        last_seen_at=now,
    )
    db.add(sess)
    await db.flush()
    await record_audit_log(
        db,
        actor_user_id=user.id,
        actor_role=user.role,
        action="USER_LOGGED_IN",
        target_type="SESSION",
        target_id=str(sess.id),
        ip_address=ip_addr,
    )
    await db.commit()

    access_token = create_access_token(
        user_id=str(user.id),
        role=user.role,
        session_id=str(sess.id),
        email=user.email,
    )
    csrf_token = generate_opaque_token(24)
    _set_auth_cookies(response, refresh_token=raw_refresh, csrf_token=csrf_token, settings=settings)
    return {
        "user": _user_summary(user, cred),
        "access_token": access_token,
        "csrf_token": csrf_token,
        "token_type": "bearer",
        "expires_in": settings.access_token_expire_minutes * 60,
    }


@router.post("/refresh")
async def refresh_session(
    request: Request,
    response: Response,
    body: RefreshRequest | None = None,
    db: AsyncSession = Depends(get_db),
):
    settings = get_settings()
    cookie_token = request.cookies.get(REFRESH_COOKIE_NAME)
    if cookie_token:
        _verify_csrf_double_submit(request)
        raw_refresh_input = cookie_token.strip()
    elif body and body.refresh_token:
        raw_refresh_input = body.refresh_token.strip()
    else:
        raise AuthenticationError("MISSING_REFRESH_TOKEN", "Refresh session cookie is required.")

    token_hash = hash_token(raw_refresh_input)
    res = await db.execute(
        select(UserSession).where(UserSession.refresh_token_hash == token_hash).with_for_update()
    )
    sess = res.scalar_one_or_none()
    if sess is None:
        raise AuthenticationError("INVALID_REFRESH_TOKEN", "Refresh token is invalid.")

    now = datetime.now(UTC)
    if sess.is_revoked:
        # Refresh token reuse detected -> revoke entire token family immediately
        await db.execute(
            update(UserSession)
            .where(UserSession.token_family_id == sess.token_family_id)
            .values(is_revoked=True, revoked_reason="REFRESH_TOKEN_REUSE_DETECTED")
        )
        await record_audit_log(
            db,
            actor_user_id=sess.user_id,
            actor_role=None,
            action="SESSION_FAMILY_REVOKED_REUSE",
            target_type="SESSION_FAMILY",
            target_id=str(sess.token_family_id),
            reason="Rotated refresh token was replayed",
            ip_address=get_client_ip(request),
        )
        await db.commit()
        _clear_auth_cookies(response, settings)
        raise AuthenticationError("TOKEN_REUSE_DETECTED", "Session family revoked due to token reuse.")

    if sess.expires_at <= now:
        sess.is_revoked = True
        sess.revoked_reason = "EXPIRED"
        await db.commit()
        _clear_auth_cookies(response, settings)
        raise AuthenticationError("REFRESH_TOKEN_EXPIRED", "Refresh token expired.")

    user = await db.get(User, sess.user_id)
    if user is None or user.status != UserStatus.ACTIVE.value:
        raise AuthenticationError("ACCOUNT_UNAVAILABLE", "User account is not active.")

    # Rotate refresh token atomically under row lock (revoke old row, create child row in same family)
    sess.is_revoked = True
    sess.revoked_reason = "ROTATED"

    new_refresh = generate_opaque_token(32)
    new_sess = UserSession(
        user_id=user.id,
        token_family_id=sess.token_family_id,
        refresh_token_hash=hash_token(new_refresh),
        device_name=sess.device_name,
        ip_address=get_client_ip(request) or sess.ip_address,
        user_agent=request.headers.get("user-agent", sess.user_agent or "")[:300],
        expires_at=now + timedelta(days=settings.refresh_token_expire_days),
        last_seen_at=now,
    )
    db.add(new_sess)
    await db.commit()

    access_token = create_access_token(
        user_id=str(user.id),
        role=user.role,
        session_id=str(new_sess.id),
        email=user.email,
    )
    csrf_token = generate_opaque_token(24)
    _set_auth_cookies(response, refresh_token=new_refresh, csrf_token=csrf_token, settings=settings)
    return {
        "access_token": access_token,
        "csrf_token": csrf_token,
        "token_type": "bearer",
        "expires_in": settings.access_token_expire_minutes * 60,
    }


@router.post("/logout")
async def logout(
    request: Request,
    response: Response,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    settings = get_settings()
    if request.cookies.get(REFRESH_COOKIE_NAME):
        _verify_csrf_double_submit(request)
    sess = await db.get(UserSession, auth.session.id)
    if sess is not None:
        sess.is_revoked = True
        sess.revoked_reason = "USER_LOGOUT"
    await record_audit_log(
        db,
        actor_user_id=auth.user.id,
        actor_role=auth.user.role,
        action="USER_LOGGED_OUT",
        target_type="SESSION",
        target_id=str(auth.session.id),
        ip_address=auth.ip_address,
    )
    await db.commit()
    _clear_auth_cookies(response, settings)
    return {"status": "logged_out"}


@router.post("/ws-ticket")
async def issue_websocket_ticket(
    auth: AuthContext = Depends(get_current_auth),
):
    """Issue a short-lived, single-use WebSocket ticket so JWTs never appear in URL query strings."""
    settings = get_settings()
    await rate_limiter.check_and_increment(
        f"auth:ws-ticket:{auth.user.id}", limit=20, window_seconds=60, fail_closed=True
    )
    ticket = await rate_limiter.issue_ws_ticket(
        user_id=str(auth.user.id),
        session_id=str(auth.session.id),
        ttl_seconds=settings.ws_ticket_ttl_seconds,
    )
    return {"ticket": ticket, "expires_in": settings.ws_ticket_ttl_seconds}


@router.post("/verify-otp")
async def verify_otp(
    body: VerifyOtpRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    await rate_limiter.check_and_increment(
        f"auth:otp-verify:{auth.user.id}", limit=10, window_seconds=300, fail_closed=True
    )
    cred = await db.get(UserCredential, auth.user.id)
    user = await db.get(User, auth.user.id)
    if cred is None or user is None:
        raise AuthenticationError("USER_NOT_FOUND", "Account credentials not found.")
    now = datetime.now(UTC)
    max_otp_attempts = 5

    if body.channel == "email":
        if not cred.email_otp_hash or not cred.email_otp_expires_at or cred.email_otp_expires_at < now:
            raise ValidationError("OTP_EXPIRED", "Email OTP is missing or expired.")
        if not verify_otp_digest(body.otp, cred.email_otp_hash, context="email_otp"):
            cred.otp_failed_attempts += 1
            if cred.otp_failed_attempts >= max_otp_attempts:
                cred.email_otp_hash = None
                cred.email_otp_expires_at = None
                cred.otp_failed_attempts = 0
                await db.commit()
                raise ValidationError("OTP_MAX_ATTEMPTS_EXCEEDED", "Too many wrong OTP codes; request a new code.")
            await db.commit()
            raise ValidationError("INVALID_OTP", "Invalid email verification OTP.")
        user.email_verified = True
        cred.email_otp_hash = None
        cred.email_otp_expires_at = None
        cred.otp_failed_attempts = 0
    else:
        if not cred.phone_otp_hash or not cred.phone_otp_expires_at or cred.phone_otp_expires_at < now:
            raise ValidationError("OTP_EXPIRED", "Phone OTP is missing or expired.")
        if not verify_otp_digest(body.otp, cred.phone_otp_hash, context="phone_otp"):
            cred.otp_failed_attempts += 1
            if cred.otp_failed_attempts >= max_otp_attempts:
                cred.phone_otp_hash = None
                cred.phone_otp_expires_at = None
                cred.otp_failed_attempts = 0
                await db.commit()
                raise ValidationError("OTP_MAX_ATTEMPTS_EXCEEDED", "Too many wrong OTP codes; request a new code.")
            await db.commit()
            raise ValidationError("INVALID_OTP", "Invalid phone verification OTP.")
        user.phone_verified = True
        cred.phone_otp_hash = None
        cred.phone_otp_expires_at = None
        cred.otp_failed_attempts = 0

    if user.email_verified and user.phone_verified and user.kyc_tier == KycTier.BASIC.value:
        user.kyc_tier = KycTier.VERIFIED.value

    await db.commit()
    return {
        "email_verified": user.email_verified,
        "phone_verified": user.phone_verified,
        "kyc_tier": user.kyc_tier,
    }


@router.post("/resend-otp")
async def resend_otp(
    channel: str = "email",
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    await rate_limiter.check_and_increment(
        f"auth:otp-resend:{auth.user.id}", limit=5, window_seconds=300, fail_closed=True
    )
    if channel not in ("email", "phone"):
        raise ValidationError("INVALID_CHANNEL", "Channel must be 'email' or 'phone'.")
    settings = get_settings()
    cred = await db.get(UserCredential, auth.user.id)
    if cred is None:
        raise AuthenticationError("CREDENTIAL_NOT_FOUND", "User credentials not found.")
    now = datetime.now(UTC)
    otp = generate_numeric_otp(6)
    cred.otp_failed_attempts = 0
    if channel == "email":
        cred.email_otp_hash = hash_otp(otp, context="email_otp")
        cred.email_otp_expires_at = now + timedelta(minutes=15)
    else:
        cred.phone_otp_hash = hash_otp(otp, context="phone_otp")
        cred.phone_otp_expires_at = now + timedelta(minutes=15)
    await db.commit()
    resp: dict = {"status": "otp_sent", "channel": channel}
    if settings.enable_dev_otp_echo and settings.is_dev_or_test:
        resp["dev_otp"] = otp
    return resp


@router.post("/password-reset/request")
async def request_password_reset(
    body: PasswordResetRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    ip_addr = get_client_ip(request)
    await rate_limiter.check_and_increment(
        f"auth:pwreset-req:{ip_addr}", limit=5, window_seconds=300, fail_closed=True
    )
    settings = get_settings()
    res = await db.execute(select(User).where(User.email == body.email.strip().lower()))
    user = res.scalar_one_or_none()
    if user is None:
        return {"status": "if_account_exists_reset_sent"}

    await rate_limiter.check_and_increment(
        f"auth:pwreset-user:{user.id}", limit=5, window_seconds=300, fail_closed=True
    )
    cred = await db.get(UserCredential, user.id)
    if cred is None:
        return {"status": "if_account_exists_reset_sent"}
    raw_token = generate_opaque_token(24)
    cred.reset_token_hash = hash_otp(raw_token, context="pw_reset")
    cred.reset_token_expires_at = datetime.now(UTC) + timedelta(minutes=20)
    await db.commit()

    resp = {"status": "if_account_exists_reset_sent"}
    if settings.enable_dev_otp_echo and settings.is_dev_or_test:
        resp["dev_reset_token"] = raw_token
    return resp


@router.post("/password-reset/confirm")
async def confirm_password_reset(
    body: PasswordResetConfirmRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    ip_addr = get_client_ip(request)
    await rate_limiter.check_and_increment(
        f"auth:pwreset-confirm:{ip_addr}", limit=5, window_seconds=300, fail_closed=True
    )
    res = await db.execute(select(User).where(User.email == body.email.strip().lower()))
    user = res.scalar_one_or_none()
    if user is None:
        verify_dummy_password(body.new_password)
        raise ValidationError("INVALID_RESET_TOKEN", "Reset token is invalid or expired.")
    cred = await db.get(UserCredential, user.id)
    now = datetime.now(UTC)
    if (
        cred is None
        or not cred.reset_token_hash
        or not cred.reset_token_expires_at
        or cred.reset_token_expires_at < now
        or not verify_otp_digest(body.reset_token.strip(), cred.reset_token_hash, context="pw_reset")
    ):
        raise ValidationError("INVALID_RESET_TOKEN", "Reset token is invalid or expired.")

    cred.password_hash = hash_password(body.new_password)
    cred.reset_token_hash = None
    cred.reset_token_expires_at = None
    await db.execute(
        update(UserSession)
        .where(UserSession.user_id == user.id)
        .values(is_revoked=True, revoked_reason="PASSWORD_RESET")
    )
    await record_audit_log(
        db,
        actor_user_id=user.id,
        actor_role=user.role,
        action="PASSWORD_RESET_CONFIRMED",
        target_type="USER",
        target_id=str(user.id),
    )
    await db.commit()
    return {"status": "password_updated"}


@router.post("/change-password")
async def change_password(
    body: ChangePasswordRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    cred = await db.get(UserCredential, auth.user.id)
    if cred is None or not verify_password(body.current_password, cred.password_hash):
        raise AuthenticationError("INVALID_CURRENT_PASSWORD", "Current password is incorrect.")
    cred.password_hash = hash_password(body.new_password)
    await db.execute(
        update(UserSession)
        .where(
            UserSession.user_id == auth.user.id,
            UserSession.id != auth.session.id,
            UserSession.is_revoked.is_(False),
        )
        .values(is_revoked=True, revoked_reason="PASSWORD_CHANGED")
    )
    await record_audit_log(
        db,
        actor_user_id=auth.user.id,
        actor_role=auth.user.role,
        action="PASSWORD_CHANGED",
        target_type="USER",
        target_id=str(auth.user.id),
        ip_address=auth.ip_address,
    )
    await db.commit()
    return {"status": "password_changed"}


@router.post("/mfa/setup")
async def setup_mfa(
    body: MfaSetupRequest | None = Body(default=None),
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    await rate_limiter.check_and_increment(
        f"auth:mfa:{auth.user.id}", limit=8, window_seconds=300, fail_closed=True
    )
    cred = await db.get(UserCredential, auth.user.id)
    if cred is None:
        raise AuthenticationError("CREDENTIAL_NOT_FOUND", "User credentials not found.")
    if cred.mfa_enabled:
        reauth_ok = auth.step_up_verified
        if not reauth_ok and body and body.current_totp_code:
            reauth_ok = _verify_mfa_second_factor(
                cred=cred, totp_code=body.current_totp_code, recovery_code=None
            )
        if not reauth_ok:
            raise AuthorizationError(
                "MFA_ALREADY_ENABLED",
                "MFA is already enabled. Authenticate with your current authenticator code before rotating.",
            )
    secret = generate_mfa_secret()
    cred.mfa_secret = encrypt_mfa_secret(secret)
    cred.last_totp_step = None
    await db.commit()
    return {
        "secret": secret,
        "provisioning_uri": get_totp_uri(secret, auth.user.email),
    }


@router.post("/mfa/enable")
async def enable_mfa(
    body: MfaVerifyRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    await rate_limiter.check_and_increment(
        f"auth:mfa:{auth.user.id}", limit=8, window_seconds=300, fail_closed=True
    )
    settings = get_settings()
    user = await db.get(User, auth.user.id)
    cred = await db.get(UserCredential, auth.user.id)
    if user is None or cred is None or not cred.mfa_secret:
        raise ValidationError("MFA_NOT_INITIALIZED", "Run /auth/mfa/setup first.")
    try:
        mfa_ok = _verify_mfa_second_factor(cred=cred, totp_code=body.code, recovery_code=None)
    except AuthenticationError:
        await _record_auth_failure(db, user=user, settings=settings, ip_addr=auth.ip_address, reason_prefix="MFA")
        raise
    if not mfa_ok:
        await _record_auth_failure(db, user=user, settings=settings, ip_addr=auth.ip_address, reason_prefix="MFA")
        raise ValidationError("INVALID_MFA_CODE", "Invalid TOTP verification code.")
    user.failed_login_attempts = 0
    cred.mfa_enabled = True
    recovery_plain, recovery_hashes = generate_recovery_codes(8)
    cred.mfa_recovery_hashes = recovery_hashes
    await record_audit_log(
        db,
        actor_user_id=auth.user.id,
        actor_role=auth.user.role,
        action="MFA_ENABLED",
        target_type="USER",
        target_id=str(auth.user.id),
        ip_address=auth.ip_address,
    )
    await db.commit()
    return {"mfa_enabled": True, "recovery_codes": recovery_plain}


@router.post("/mfa/disable")
async def disable_mfa(
    body: MfaVerifyRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    await rate_limiter.check_and_increment(
        f"auth:mfa:{auth.user.id}", limit=8, window_seconds=300, fail_closed=True
    )
    settings = get_settings()
    user = await db.get(User, auth.user.id)
    cred = await db.get(UserCredential, auth.user.id)
    if user is None or cred is None or not cred.mfa_enabled or not cred.mfa_secret:
        raise ValidationError("MFA_NOT_ENABLED", "MFA is not currently enabled.")
    try:
        mfa_ok = _verify_mfa_second_factor(cred=cred, totp_code=body.code, recovery_code=None)
    except AuthenticationError:
        await _record_auth_failure(db, user=user, settings=settings, ip_addr=auth.ip_address, reason_prefix="MFA")
        raise
    if not mfa_ok:
        await _record_auth_failure(db, user=user, settings=settings, ip_addr=auth.ip_address, reason_prefix="MFA")
        raise ValidationError("INVALID_MFA_CODE", "Invalid TOTP verification code.")
    user.failed_login_attempts = 0
    cred.mfa_enabled = False
    cred.mfa_secret = None
    cred.mfa_recovery_hashes = []
    cred.last_totp_step = None
    await record_audit_log(
        db,
        actor_user_id=auth.user.id,
        actor_role=auth.user.role,
        action="MFA_DISABLED",
        target_type="USER",
        target_id=str(auth.user.id),
        ip_address=auth.ip_address,
    )
    await db.commit()
    return {"mfa_enabled": False}


@router.post("/pin/setup")
async def setup_transaction_pin(
    body: SetupPinRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    await rate_limiter.check_and_increment(
        f"auth:pin-setup:{auth.user.id}", limit=8, window_seconds=300, fail_closed=True
    )
    cred = await db.get(UserCredential, auth.user.id)
    if cred is None:
        raise AuthenticationError("CREDENTIAL_NOT_FOUND", "User credentials not found.")
    authorized = False
    if body.current_password and verify_password(body.current_password, cred.password_hash):
        authorized = True
    elif body.current_pin and cred.transaction_pin_hash:
        authorized = await verify_transaction_pin_for_user(
            db,
            user_id=auth.user.id,
            user_role=auth.role.value,
            raw_pin=body.current_pin,
            ip_address=auth.ip_address,
        )
    if not authorized:
        raise AuthenticationError(
            "PIN_SETUP_AUTH_FAILED",
            "Confirm your account password (or current Transaction PIN) to update your PIN.",
        )
    await set_user_transaction_pin(
        db,
        user_id=auth.user.id,
        user_role=auth.role.value,
        new_pin=body.pin,
        enable_for_payments=body.enable_for_payments,
        ip_address=auth.ip_address,
    )
    await db.commit()
    return {
        "has_transaction_pin": True,
        "require_pin_on_payments": cred.require_pin_on_payments,
    }


@router.post("/pin/toggle")
async def toggle_transaction_pin_requirement(
    body: TogglePinRequirementRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    await rate_limiter.check_and_increment(
        f"auth:pin-toggle:{auth.user.id}", limit=10, window_seconds=300, fail_closed=True
    )
    cred = await db.get(UserCredential, auth.user.id)
    if cred is None:
        raise AuthenticationError("CREDENTIAL_NOT_FOUND", "User credentials not found.")
    if not cred.transaction_pin_hash:
        raise ValidationError("PIN_NOT_SET", "Set a Transaction PIN first before enabling PIN protection.")

    verified = False
    if body.password and verify_password(body.password, cred.password_hash):
        verified = True
    elif body.pin:
        verified = await verify_transaction_pin_for_user(
            db,
            user_id=auth.user.id,
            user_role=auth.role.value,
            raw_pin=body.pin,
            ip_address=auth.ip_address,
        )
    if not verified:
        raise AuthenticationError("INVALID_CREDENTIALS", "Verify with your Transaction PIN or account password.")

    cred.require_pin_on_payments = body.require_pin_on_payments
    await record_audit_log(
        db,
        actor_user_id=auth.user.id,
        actor_role=auth.role.value,
        action="TRANSACTION_PIN_POLICY_UPDATED",
        target_type="USER",
        target_id=str(auth.user.id),
        new_state={"require_pin_on_payments": body.require_pin_on_payments},
        ip_address=auth.ip_address,
    )
    await db.commit()
    return {
        "has_transaction_pin": True,
        "require_pin_on_payments": cred.require_pin_on_payments,
    }


@router.post("/step-up")
async def issue_step_up_token(
    body: StepUpRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    """Enforce TOTP/recovery code when MFA is enabled (no password/PIN bypass); otherwise accept password or Transaction PIN."""
    await rate_limiter.check_and_increment(
        f"auth:stepup:{auth.user.id}", limit=10, window_seconds=300, fail_closed=True
    )
    settings = get_settings()
    user_res = await db.execute(select(User).where(User.id == auth.user.id).with_for_update())
    user = user_res.scalar_one_or_none()
    cred = await db.get(UserCredential, auth.user.id)
    if user is None or cred is None:
        raise AuthenticationError("CREDENTIAL_NOT_FOUND", "User credentials not found.")
    verified = False
    if cred.mfa_enabled:
        if body.totp_code or body.recovery_code:
            try:
                verified = _verify_mfa_second_factor(
                    cred=cred, totp_code=body.totp_code, recovery_code=body.recovery_code
                )
            except AuthenticationError:
                await _record_auth_failure(
                    db, user=user, settings=settings, ip_addr=auth.ip_address, reason_prefix="step-up MFA"
                )
                raise
            if verified:
                user.failed_login_attempts = 0
                await db.commit()
        if not verified:
            await _record_auth_failure(
                db, user=user, settings=settings, ip_addr=auth.ip_address, reason_prefix="step-up MFA"
            )
            raise AuthenticationError(
                "MFA_REQUIRED_FOR_STEP_UP",
                "A valid TOTP or recovery code is required for step-up verification when MFA is enabled.",
            )
    elif body.pin and cred.transaction_pin_hash:
        verified = await verify_transaction_pin_for_user(
            db,
            user_id=auth.user.id,
            user_role=auth.role.value,
            raw_pin=body.pin,
            ip_address=auth.ip_address,
        )
        if verified:
            await db.commit()
    elif body.password:
        verified = verify_password(body.password, cred.password_hash)
        if not verified:
            await _record_auth_failure(
                db, user=user, settings=settings, ip_addr=auth.ip_address, reason_prefix="step-up"
            )

    if not verified:
        raise AuthenticationError("STEP_UP_VERIFICATION_FAILED", "Valid password or MFA code required.")

    token = create_access_token(
        user_id=str(auth.user.id),
        role=auth.user.role,
        session_id=str(auth.session.id),
        email=auth.user.email,
        scope="step_up",
        expires_minutes=settings.step_up_token_expire_minutes,
    )
    return {
        "step_up_token": token,
        "expires_in": settings.step_up_token_expire_minutes * 60,
    }
