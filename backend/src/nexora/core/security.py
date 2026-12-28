import base64
import hashlib
import hmac
import secrets
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
import pyotp
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from cryptography.fernet import Fernet, InvalidToken

from nexora.core.config import get_settings
from nexora.core.exceptions import AuthenticationError

_password_hasher = PasswordHasher(
    time_cost=2,
    memory_cost=65536,
    parallelism=2,
    hash_len=32,
    salt_len=16,
)
_DUMMY_ARGON2_HASH = _password_hasher.hash("nexora-dummy-timing-equalizer-secret-2026")
_MFA_ENC_PREFIX = "enc:v1:"


def hash_password(password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _password_hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Verify plaintext password against stored Argon2id hash."""
    try:
        return _password_hasher.verify(password_hash, password)
    except VerifyMismatchError:
        return False


def verify_dummy_password(password: str) -> None:
    """Run constant-cost Argon2id check on missing users to reduce login timing side channels."""
    verify_password(password, _DUMMY_ARGON2_HASH)


def _derive_fernet(secret_material: str) -> Fernet:
    digest = hashlib.sha256(f"nexora-mfa-v1:{secret_material}".encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_mfa_secret(plaintext_secret: str) -> str:
    """Encrypt TOTP secret at rest using AES-128-CBC + HMAC-SHA256 (Fernet)."""
    settings = get_settings()
    key_material = settings.mfa_encryption_key or settings.jwt_secret_key
    token = _derive_fernet(key_material).encrypt(plaintext_secret.encode("utf-8")).decode("utf-8")
    return f"{_MFA_ENC_PREFIX}{token}"


def decrypt_mfa_secret_with_rotation(stored_secret: str) -> tuple[str, str | None]:
    """
    Decrypt stored MFA secret supporting primary key and previous rotation key.
    Returns `(plaintext_secret, reencrypted_ciphertext_or_None)`. When a secret was
    encrypted under `mfa_previous_encryption_key` (or unencrypted legacy Base32), the caller
    should persist the fresh `reencrypted_ciphertext` without logging the plaintext.
    """
    settings = get_settings()
    primary_key = settings.mfa_encryption_key or settings.jwt_secret_key
    primary_fernet = _derive_fernet(primary_key)
    if not stored_secret.startswith(_MFA_ENC_PREFIX):
        return stored_secret, encrypt_mfa_secret(stored_secret)

    token_bytes = stored_secret[len(_MFA_ENC_PREFIX) :].encode("utf-8")
    try:
        plain = primary_fernet.decrypt(token_bytes).decode("utf-8")
        return plain, None
    except InvalidToken as primary_exc:
        if settings.mfa_previous_encryption_key:
            try:
                prev_fernet = _derive_fernet(settings.mfa_previous_encryption_key)
                plain = prev_fernet.decrypt(token_bytes).decode("utf-8")
                return plain, encrypt_mfa_secret(plain)
            except InvalidToken:
                pass
        raise AuthenticationError(
            "MFA_DECRYPT_FAILED",
            "Stored MFA credential cannot be decrypted.",
        ) from primary_exc


def decrypt_mfa_secret(stored_secret: str) -> str:
    """Decrypt TOTP secret supporting primary key and previous rotation key."""
    plaintext, _ = decrypt_mfa_secret_with_rotation(stored_secret)
    return plaintext


def hash_token(token: str) -> str:
    """Compute SHA-256 hex digest for refresh tokens and session tokens."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def hash_otp(otp: str, *, context: str = "otp") -> str:
    """Compute server-keyed HMAC-SHA256 digest for short OTPs and MFA recovery codes."""
    settings = get_settings()
    key = settings.jwt_secret_key.encode("utf-8")
    msg = f"{context}:{otp.strip()}".encode()
    return hmac.new(key, msg, hashlib.sha256).hexdigest()


def verify_otp_digest(otp: str, stored_hash: str, *, context: str = "otp") -> bool:
    """Constant-time verification against keyed HMAC digest (with SHA-256 fallback for in-flight legacy OTPs)."""
    clean = otp.strip()
    if hmac.compare_digest(hash_otp(clean, context=context), stored_hash):
        return True
    return hmac.compare_digest(hash_token(clean), stored_hash)


def generate_recovery_codes(count: int = 8) -> tuple[list[str], list[str]]:
    """Generate human-readable MFA backup recovery codes and their HMAC-SHA256 digests."""
    plain_codes: list[str] = []
    hashes: list[str] = []
    alphabet = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
    for _ in range(count):
        left = "".join(secrets.choice(alphabet) for _ in range(4))
        right = "".join(secrets.choice(alphabet) for _ in range(4))
        code = f"{left}-{right}"
        plain_codes.append(code)
        hashes.append(hash_otp(code, context="mfa_recovery"))
    return plain_codes, hashes


def generate_opaque_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


def generate_numeric_otp(length: int = 6) -> str:
    upper = 10**length
    value = secrets.randbelow(upper)
    return f"{value:0{length}d}"


def create_access_token(
    user_id: str,
    role: str,
    session_id: str,
    email: str,
    scope: str = "access",
    expires_minutes: int | None = None,
) -> str:
    settings = get_settings()
    ttl = expires_minutes or settings.access_token_expire_minutes
    now = datetime.now(UTC)
    payload: dict[str, Any] = {
        "sub": user_id,
        "role": role,
        "sid": session_id,
        "email": email,
        "scope": scope,
        "jti": secrets.token_hex(12),
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=ttl)).timestamp()),
    }
    return jwt.encode(
        payload,
        settings.jwt_secret_key,
        algorithm=settings.jwt_algorithm,
        headers={"kid": settings.jwt_key_id},
    )


def decode_access_token(token: str, expected_scope: str = "access") -> dict[str, Any]:
    settings = get_settings()
    keys_to_try = [settings.jwt_secret_key]
    if settings.jwt_previous_secret_key:
        keys_to_try.append(settings.jwt_previous_secret_key)

    payload: dict[str, Any] | None = None
    last_exc: Exception | None = None
    for candidate_key in keys_to_try:
        try:
            payload = jwt.decode(
                token,
                candidate_key,
                algorithms=[settings.jwt_algorithm],
                options={"require": ["sub", "role", "sid", "exp", "scope"]},
            )
            break
        except jwt.ExpiredSignatureError as exc:
            raise AuthenticationError("TOKEN_EXPIRED", "Access token has expired.") from exc
        except jwt.PyJWTError as exc:
            last_exc = exc

    if payload is None:
        raise AuthenticationError("INVALID_TOKEN", "Invalid authentication token.") from last_exc

    if payload.get("scope") != expected_scope:
        raise AuthenticationError(
            "INVALID_TOKEN_SCOPE",
            f"Expected token scope '{expected_scope}'.",
        )
    return payload


def generate_mfa_secret() -> str:
    return pyotp.random_base32()


def get_totp_uri(secret: str, email: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=email, issuer_name="NexaPay")


def verify_totp_code_with_step(secret: str, code: str) -> tuple[bool, int | None]:
    """Verify TOTP code across +/-1 step window and return the matched 30s time-step index for replay checks."""
    clean = code.strip()
    if not clean.isdigit():
        return False, None
    totp = pyotp.TOTP(secret)
    now_ts = int(time.time())
    base_step = now_ts // totp.interval
    for offset in (0, -1, 1):
        candidate_step = base_step + offset
        expected = totp.at(candidate_step * totp.interval)
        if hmac.compare_digest(expected, clean):
            return True, candidate_step
    return False, None


def verify_totp_code(secret: str, code: str) -> bool:
    ok, _ = verify_totp_code_with_step(secret, code)
    return ok


def sign_webhook_payload(raw_body: bytes, timestamp: str, secret: str | None = None) -> str:
    """Compute HMAC-SHA256 signature over '<timestamp>.<raw_body>'."""
    settings = get_settings()
    key = (secret or settings.provider_webhook_secret).encode("utf-8")
    message = f"{timestamp}.".encode() + raw_body
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def verify_webhook_signature_with_key_slot(
    raw_body: bytes,
    timestamp: str | None,
    signature: str | None,
    secret: str | None = None,
) -> str:
    """Validate HMAC-SHA256 webhook signature and return matched key slot ('PRIMARY' or 'PREVIOUS')."""
    settings = get_settings()
    if not timestamp or not signature:
        raise AuthenticationError(
            "MISSING_WEBHOOK_SIGNATURE",
            "Missing webhook signature or timestamp header.",
        )
    try:
        ts_int = int(timestamp)
    except ValueError as exc:
        raise AuthenticationError("INVALID_WEBHOOK_TIMESTAMP", "Invalid webhook timestamp.") from exc

    now_ts = int(datetime.now(UTC).timestamp())
    if abs(now_ts - ts_int) > settings.webhook_replay_window_seconds:
        raise AuthenticationError(
            "EXPIRED_WEBHOOK_TIMESTAMP",
            "Webhook timestamp is outside the permitted replay window.",
        )

    expected = sign_webhook_payload(raw_body, timestamp, secret=secret)
    sig_clean = signature.strip()
    if hmac.compare_digest(expected, sig_clean):
        return "PRIMARY"

    if secret is None and settings.provider_webhook_previous_secret:
        prev_expected = sign_webhook_payload(
            raw_body, timestamp, secret=settings.provider_webhook_previous_secret
        )
        if hmac.compare_digest(prev_expected, sig_clean):
            return "PREVIOUS"

    raise AuthenticationError("INVALID_WEBHOOK_SIGNATURE", "Webhook signature verification failed.")


def verify_webhook_signature(
    raw_body: bytes,
    timestamp: str | None,
    signature: str | None,
    secret: str | None = None,
) -> None:
    """Validate HMAC-SHA256 webhook signature and timestamp replay window."""
    verify_webhook_signature_with_key_slot(raw_body, timestamp, signature, secret=secret)
