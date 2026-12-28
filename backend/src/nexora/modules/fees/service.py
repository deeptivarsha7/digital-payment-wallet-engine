import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.exceptions import ConflictError, NotFoundError, ValidationError
from nexora.core.money import validate_currency, validate_positive_minor
from nexora.modules.audit.service import record_audit_log
from nexora.modules.fees.models import FeePolicy

ALLOWED_FEE_OPERATIONS = frozenset({"MERCHANT_PAYMENT", "WITHDRAWAL", "FX_SELL", "TRANSFER"})


def serialize_fee_policy(policy: FeePolicy) -> dict[str, Any]:
    return {
        "id": str(policy.id),
        "policy_version": policy.policy_version,
        "operation_type": policy.operation_type,
        "currency": policy.currency,
        "flat_fee_minor": policy.flat_fee_minor,
        "fee_bps": policy.fee_bps,
        "min_fee_minor": policy.min_fee_minor,
        "max_fee_minor": policy.max_fee_minor,
        "is_active": policy.is_active,
        "description": policy.description,
        "created_by_user_id": str(policy.created_by_user_id) if policy.created_by_user_id else None,
        "created_at": policy.created_at.isoformat(),
    }


def _validate_policy_operation(operation_type: str) -> str:
    op = operation_type.strip().upper()
    if op not in ALLOWED_FEE_OPERATIONS:
        raise ValidationError(
            "INVALID_FEE_OPERATION",
            f"Unsupported fee policy operation '{operation_type}'. Allowed: {sorted(ALLOWED_FEE_OPERATIONS)}",
        )
    return op


async def get_active_fee_policy(
    session: AsyncSession,
    *,
    operation_type: str,
    currency: str,
) -> FeePolicy | None:
    op = _validate_policy_operation(operation_type)
    spec = validate_currency(currency)
    res = await session.execute(
        select(FeePolicy).where(
            FeePolicy.operation_type == op,
            FeePolicy.currency == spec.code,
            FeePolicy.is_active.is_(True),
        )
    )
    return res.scalar_one_or_none()


async def calculate_fee_for_operation(
    session: AsyncSession,
    *,
    operation_type: str,
    currency: str,
    amount_minor: int,
) -> tuple[int, int]:
    """Return `(fee_minor, policy_version)` using exact integer basis-point arithmetic."""
    validate_positive_minor(amount_minor)
    policy = await get_active_fee_policy(session, operation_type=operation_type, currency=currency)
    if policy is None:
        return 0, 0
    variable_fee = (amount_minor * policy.fee_bps) // 10_000
    fee = policy.flat_fee_minor + variable_fee
    if policy.min_fee_minor > 0 and fee < policy.min_fee_minor:
        fee = policy.min_fee_minor
    if policy.max_fee_minor is not None and fee > policy.max_fee_minor:
        fee = policy.max_fee_minor
    if fee >= amount_minor and amount_minor > 1:
        fee = amount_minor - 1
    elif fee >= amount_minor:
        fee = 0
    return fee, policy.policy_version


async def create_fee_policy_version(
    session: AsyncSession,
    *,
    operation_type: str,
    currency: str,
    flat_fee_minor: int,
    fee_bps: int,
    min_fee_minor: int,
    max_fee_minor: int | None,
    description: str,
    actor_user_id: uuid.UUID,
    actor_role: str,
) -> FeePolicy:
    op = _validate_policy_operation(operation_type)
    spec = validate_currency(currency)
    if flat_fee_minor < 0 or min_fee_minor < 0:
        raise ValidationError("INVALID_FEE_BOUNDS", "Fee amounts cannot be negative.")
    if fee_bps < 0 or fee_bps > 2500:
        raise ValidationError("INVALID_FEE_BPS", "Fee basis points must be between 0 and 2500.")
    if max_fee_minor is not None and max_fee_minor < min_fee_minor:
        raise ValidationError("INVALID_FEE_RANGE", "max_fee_minor must be >= min_fee_minor.")

    res = await session.execute(
        select(FeePolicy)
        .where(FeePolicy.operation_type == op, FeePolicy.currency == spec.code)
        .order_by(FeePolicy.policy_version.desc())
        .with_for_update()
    )
    existing = list(res.scalars().all())
    next_version = (existing[0].policy_version + 1) if existing else 1

    prev_active: dict[str, Any] | None = None
    for row in existing:
        if row.is_active:
            prev_active = serialize_fee_policy(row)
            row.is_active = False
    await session.flush()

    policy = FeePolicy(
        policy_version=next_version,
        operation_type=op,
        currency=spec.code,
        flat_fee_minor=flat_fee_minor,
        fee_bps=fee_bps,
        min_fee_minor=min_fee_minor,
        max_fee_minor=max_fee_minor,
        is_active=True,
        description=description.strip(),
        created_by_user_id=actor_user_id,
        created_at=datetime.now(UTC),
    )
    session.add(policy)
    await session.flush()

    await record_audit_log(
        session,
        actor_user_id=actor_user_id,
        actor_role=actor_role,
        action="FEE_POLICY_VERSION_CREATED",
        target_type="FEE_POLICY",
        target_id=str(policy.id),
        reason=description,
        previous_state=prev_active,
        new_state=serialize_fee_policy(policy),
    )
    return policy


async def rollback_fee_policy_version(
    session: AsyncSession,
    *,
    operation_type: str,
    currency: str,
    target_version: int,
    reason: str,
    actor_user_id: uuid.UUID,
    actor_role: str,
) -> FeePolicy:
    op = _validate_policy_operation(operation_type)
    spec = validate_currency(currency)
    res = await session.execute(
        select(FeePolicy)
        .where(FeePolicy.operation_type == op, FeePolicy.currency == spec.code)
        .order_by(FeePolicy.policy_version.desc())
        .with_for_update()
    )
    rows = list(res.scalars().all())
    target = next((r for r in rows if r.policy_version == target_version), None)
    if target is None:
        raise NotFoundError(
            "FEE_POLICY_NOT_FOUND",
            f"Fee policy v{target_version} for {op}/{spec.code} was not found.",
        )
    if target.is_active:
        raise ConflictError("FEE_POLICY_ALREADY_ACTIVE", f"Fee policy v{target_version} is already active.")

    prev_active: dict[str, Any] | None = None
    for row in rows:
        if row.is_active:
            prev_active = serialize_fee_policy(row)
            row.is_active = False
    await session.flush()

    target.is_active = True
    await session.flush()

    await record_audit_log(
        session,
        actor_user_id=actor_user_id,
        actor_role=actor_role,
        action="FEE_POLICY_ROLLBACK",
        target_type="FEE_POLICY",
        target_id=str(target.id),
        reason=reason,
        previous_state=prev_active,
        new_state=serialize_fee_policy(target),
    )
    return target
