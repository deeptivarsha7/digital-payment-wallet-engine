import re
import secrets
import uuid

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.exceptions import ConflictError, ValidationError
from nexora.modules.user.models import User
from nexora.modules.wallet.models import Wallet

_HANDLE_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{2,35}$")


def mask_email(email: str) -> str:
    local, _, domain = email.partition("@")
    return f"{local[:2]}***@{domain}" if len(local) > 2 else f"***@{domain}"


def mask_phone(phone: str) -> str:
    digits = phone.strip()
    if len(digits) <= 4:
        return "****"
    return f"{digits[:3]}{'•' * max(2, len(digits) - 7)}{digits[-4:]}"


def normalize_pay_handle(raw: str) -> str:
    cleaned = raw.strip().lstrip("@").lower()
    if not _HANDLE_PATTERN.match(cleaned):
        raise ValidationError(
            "INVALID_PAY_HANDLE",
            "Pay handle must be 3-36 chars starting with alphanumeric (letters, digits, '.', '_', '-').",
        )
    return cleaned


async def generate_unique_pay_handle(session: AsyncSession, seed_hint: str) -> str:
    base = re.sub(r"[^a-z0-9._-]", "", seed_hint.strip().lower())
    base = re.sub(r"^[^a-z0-9]+", "", base)[:24]
    if len(base) < 3:
        base = f"user{secrets.token_hex(2)}"
    candidate = base
    for attempt in range(6):
        exists = (
            await session.execute(
                select(User.id).where(func.lower(User.pay_handle) == candidate)
            )
        ).scalar_one_or_none()
        if exists is None:
            return candidate
        candidate = f"{base[:20]}{secrets.token_hex(2)}" if attempt < 4 else f"nx{secrets.token_hex(4)}"
    return f"nx{secrets.token_hex(5)}"


async def resolve_user_by_identifier(
    session: AsyncSession,
    *,
    user_id: uuid.UUID | None = None,
    email: str | None = None,
    identifier: str | None = None,
) -> User | None:
    """Resolve an active or registered user by UUID, email, @pay_handle, phone number, or NXW wallet ref."""
    if user_id is not None:
        return await session.get(User, user_id)

    raw = (identifier or email or "").strip()
    if not raw:
        return None

    # 1. Exact UUID
    try:
        parsed_uuid = uuid.UUID(raw)
        u = await session.get(User, parsed_uuid)
        if u is not None:
            return u
    except ValueError:
        pass

    # 2. Wallet reference (NXW-...)
    if raw.upper().startswith("NXW-"):
        w = (
            await session.execute(select(Wallet).where(Wallet.wallet_reference == raw.upper()))
        ).scalar_one_or_none()
        if w is not None:
            return await session.get(User, w.user_id)

    # 3. Email lookup (if email explicitly passed or string contains '@' with domain dot)
    if email is not None and not identifier:
        return (await session.execute(select(User).where(func.lower(User.email) == raw.lower()))).scalar_one_or_none()

    if "@" in raw and "." in raw.partition("@")[2]:
        u = (await session.execute(select(User).where(func.lower(User.email) == raw.lower()))).scalar_one_or_none()
        if u is not None:
            return u

    # 4. @pay_handle lookup
    handle_cand = raw.lstrip("@").lower()
    if _HANDLE_PATTERN.match(handle_cand):
        u = (
            await session.execute(select(User).where(func.lower(User.pay_handle) == handle_cand))
        ).scalar_one_or_none()
        if u is not None:
            return u

    # 5. Phone number lookup (exact or normalized trailing digits match for local numbers)
    phone_clean = re.sub(r"[\s()-]", "", raw)
    digits_only = re.sub(r"\D", "", phone_clean)
    if len(digits_only) >= 8:
        res = await session.execute(
            select(User).where(
                or_(
                    User.phone == phone_clean,
                    User.phone.endswith(digits_only[-10:] if len(digits_only) >= 10 else digits_only),
                )
            )
        )
        matches = res.scalars().all()
        if len(matches) == 1:
            return matches[0]

    return None


async def assign_custom_pay_handle(session: AsyncSession, *, user: User, raw_handle: str) -> str:
    handle = normalize_pay_handle(raw_handle)
    existing = (
        await session.execute(
            select(User).where(func.lower(User.pay_handle) == handle, User.id != user.id)
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise ConflictError("PAY_HANDLE_TAKEN", f"Handle '@{handle}' is already claimed by another user.")
    user.pay_handle = handle
    return handle
