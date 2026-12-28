import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.config import get_settings
from nexora.core.database import get_session_factory
from nexora.core.enums import KycTier, RiskDecision, TransactionStatus, TransactionType, WalletStatus
from nexora.core.exceptions import RiskRejectedError
from nexora.core.logging import request_id_ctx
from nexora.core.metrics import RISK_DECISIONS_TOTAL
from nexora.core.money import validate_currency
from nexora.modules.ledger.models import LedgerTransaction
from nexora.modules.limits.models import TransactionLimit
from nexora.modules.risk.models import RiskAssessment
from nexora.modules.user.models import User
from nexora.modules.wallet.models import Wallet


def _kyc_tier_caps(tier: str, scale: int, *, strict: bool) -> tuple[int, int]:
    """Return (daily_cap_minor, monthly_cap_minor) scaled by currency minor-unit factor."""
    if tier == KycTier.FULL.value:
        return (1_000_000 * scale, 5_000_000 * scale)
    if tier == KycTier.VERIFIED.value:
        return (250_000 * scale, 1_000_000 * scale)
    if strict:
        return (10_000 * scale, 25_000 * scale)
    return (250_000 * scale, 1_000_000 * scale)


@dataclass
class RiskResult:
    assessment: RiskAssessment
    decision: RiskDecision
    reason_codes: list[str]
    risk_score: int


async def evaluate_outgoing_risk(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    wallet: Wallet,
    operation: str,
    amount_minor: int,
    currency: str,
    destination_wallet_id: uuid.UUID | None = None,
    step_up_verified: bool = False,
    enforce: bool = True,
) -> RiskResult:
    """
    Evaluate deterministic risk, limit, and velocity rules for outgoing financial operations.
    Persists an auditable RiskAssessment row and raises RiskRejectedError if blocked/challenged.
    """
    spec = validate_currency(currency)
    scale = 10**spec.minor_unit_digits
    now = datetime.now(UTC)
    reason_codes: list[str] = []
    score = 0
    decision = RiskDecision.ALLOW

    # Rule 1: Wallet status
    if wallet.status != WalletStatus.ACTIVE.value:
        reason_codes.append(f"WALLET_STATUS_{wallet.status}")
        score = 100
        decision = RiskDecision.REJECT

    # Rule 2 & 3: Deterministic hierarchy User -> TransactionLimit (FOR UPDATE) so
    # both user-wide KYC ceilings (across all user wallets in currency) and per-wallet limits serialize cleanly.
    settings = get_settings()
    user_stmt = select(User).where(User.id == user_id)
    if enforce:
        user_stmt = user_stmt.with_for_update(key_share=True)
    user_row = (await session.execute(user_stmt)).scalar_one_or_none()

    limits_stmt = select(TransactionLimit).where(TransactionLimit.wallet_id == wallet.id)
    if enforce:
        limits_stmt = limits_stmt.with_for_update()
    limits_res = await session.execute(limits_stmt)
    limits = limits_res.scalar_one_or_none()
    if limits is None and enforce:
        await session.execute(select(Wallet.id).where(Wallet.id == wallet.id).with_for_update(key_share=True))

    if limits is not None and decision != RiskDecision.REJECT:
        kyc_tier = user_row.kyc_tier if user_row is not None else KycTier.BASIC.value
        tier_daily_cap, tier_monthly_cap = _kyc_tier_caps(
            kyc_tier,
            scale,
            strict=settings.is_non_dev or settings.require_verified_contact_for_payouts,
        )

        if amount_minor > limits.per_transaction_limit_minor:
            reason_codes.append("PER_TRANSACTION_LIMIT_EXCEEDED")
            score = max(score, 90)
            decision = RiskDecision.REJECT

        tz = ZoneInfo(settings.limit_timezone)
        local_now = now.astimezone(tz)
        day_key = local_now.strftime("%Y-%m-%d")
        month_key = local_now.strftime("%Y-%m")
        day_start = local_now.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)
        month_start = local_now.replace(day=1, hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)

        outgoing_types = (
            TransactionType.TRANSFER.value,
            TransactionType.WITHDRAWAL.value,
            TransactionType.MERCHANT_PAYMENT.value,
            TransactionType.FX_SELL.value,
            TransactionType.MERCHANT_SETTLEMENT.value,
        )
        counted_statuses = (
            TransactionStatus.SUCCEEDED.value,
            TransactionStatus.PENDING.value,
            TransactionStatus.PROCESSING.value,
            TransactionStatus.UNKNOWN.value,
            TransactionStatus.PARTIALLY_REFUNDED.value,
        )
        net_spent_expr = func.coalesce(
            func.sum(LedgerTransaction.amount_minor - LedgerTransaction.refunded_amount_minor),
            0,
        )

        if limits.usage_day_key == day_key:
            daily_spent = int(limits.daily_spent_minor)
        else:
            daily_sum_res = await session.execute(
                select(net_spent_expr).where(
                    LedgerTransaction.source_wallet_id == wallet.id,
                    LedgerTransaction.tx_type.in_(outgoing_types),
                    LedgerTransaction.status.in_(counted_statuses),
                    LedgerTransaction.created_at >= day_start,
                )
            )
            daily_spent = int(daily_sum_res.scalar_one())
            if enforce:
                limits.usage_day_key = day_key
                limits.daily_spent_minor = daily_spent

        if daily_spent + amount_minor > limits.daily_limit_minor:
            reason_codes.append("DAILY_LIMIT_EXCEEDED")
            score = max(score, 90)
            decision = RiskDecision.REJECT

        # User+Currency KYC daily cap across all wallets belonging to the user
        user_daily_spent = int(
            (
                await session.execute(
                    select(net_spent_expr).where(
                        LedgerTransaction.initiator_user_id == user_id,
                        LedgerTransaction.currency == spec.code,
                        LedgerTransaction.tx_type.in_(outgoing_types),
                        LedgerTransaction.status.in_(counted_statuses),
                        LedgerTransaction.created_at >= day_start,
                    )
                )
            ).scalar_one()
        )
        if user_daily_spent + amount_minor > tier_daily_cap:
            reason_codes.append("KYC_DAILY_LIMIT_EXCEEDED")
            score = max(score, 90)
            decision = RiskDecision.REJECT

        if limits.usage_month_key == month_key:
            monthly_spent = int(limits.monthly_spent_minor)
        else:
            monthly_sum_res = await session.execute(
                select(net_spent_expr).where(
                    LedgerTransaction.source_wallet_id == wallet.id,
                    LedgerTransaction.tx_type.in_(outgoing_types),
                    LedgerTransaction.status.in_(counted_statuses),
                    LedgerTransaction.created_at >= month_start,
                )
            )
            monthly_spent = int(monthly_sum_res.scalar_one())
            if enforce:
                limits.usage_month_key = month_key
                limits.monthly_spent_minor = monthly_spent

        if monthly_spent + amount_minor > limits.monthly_limit_minor:
            reason_codes.append("MONTHLY_LIMIT_EXCEEDED")
            score = max(score, 90)
            decision = RiskDecision.REJECT

        user_monthly_spent = int(
            (
                await session.execute(
                    select(net_spent_expr).where(
                        LedgerTransaction.initiator_user_id == user_id,
                        LedgerTransaction.currency == spec.code,
                        LedgerTransaction.tx_type.in_(outgoing_types),
                        LedgerTransaction.status.in_(counted_statuses),
                        LedgerTransaction.created_at >= month_start,
                    )
                )
            ).scalar_one()
        )
        if user_monthly_spent + amount_minor > tier_monthly_cap:
            reason_codes.append("KYC_MONTHLY_LIMIT_EXCEEDED")
            score = max(score, 90)
            decision = RiskDecision.REJECT

        if decision == RiskDecision.ALLOW and amount_minor > limits.require_step_up_above_minor:
            reason_codes.append("HIGH_VALUE_STEP_UP_THRESHOLD")
            score = max(score, 55)
            decision = RiskDecision.REQUIRE_STEP_UP_AUTH

    # Rule 4: Serialized transactional velocity check (purely ACID PostgreSQL under user/limit lock)
    if decision != RiskDecision.REJECT:
        recent_1m_res = await session.execute(
            select(func.count(LedgerTransaction.id)).where(
                LedgerTransaction.initiator_user_id == user_id,
                LedgerTransaction.tx_type.in_(
                    (
                        TransactionType.TRANSFER.value,
                        TransactionType.MERCHANT_PAYMENT.value,
                        TransactionType.WITHDRAWAL.value,
                        TransactionType.FX_SELL.value,
                    )
                ),
                LedgerTransaction.created_at >= now - timedelta(seconds=60),
            )
        )
        burst_count = int(recent_1m_res.scalar_one())
        if operation in (
            "TRANSFER",
            "PAYMENT_REQUEST_ACCEPT",
            "WITHDRAWAL",
            "MERCHANT_PAYMENT",
            "MERCHANT_SETTLEMENT",
            "FX_SELL",
        ):
            if burst_count >= 50:
                reason_codes.append(
                    "RAPID_TRANSFER_VELOCITY_EXTREME" if operation == "TRANSFER" else "RAPID_OUTGOING_VELOCITY_EXTREME"
                )
                score = max(score, 95)
                decision = RiskDecision.REJECT
            elif burst_count >= 25:
                reason_codes.append(
                    "RAPID_TRANSFER_VELOCITY" if operation == "TRANSFER" else "RAPID_OUTGOING_VELOCITY"
                )
                score = max(score, 75)
                if decision != RiskDecision.REJECT:
                    decision = RiskDecision.REVIEW

    # Rule 5: Repeated failed/rejected attempts in past 15 minutes
    if decision not in (RiskDecision.REJECT, RiskDecision.REVIEW):
        window_15m = now - timedelta(minutes=15)
        fail_res = await session.execute(
            select(func.count(LedgerTransaction.id)).where(
                LedgerTransaction.initiator_user_id == user_id,
                LedgerTransaction.status == TransactionStatus.FAILED.value,
                LedgerTransaction.created_at >= window_15m,
            )
        )
        risk_fail_res = await session.execute(
            select(func.count(RiskAssessment.id)).where(
                RiskAssessment.user_id == user_id,
                RiskAssessment.decision.in_([RiskDecision.REJECT.value, RiskDecision.REVIEW.value]),
                RiskAssessment.created_at >= window_15m,
            )
        )
        recent_fails = int(fail_res.scalar_one()) + int(risk_fail_res.scalar_one())
        if recent_fails >= 5:
            reason_codes.append("REPEATED_RECENT_FAILURES")
            score = max(score, 70)
            decision = RiskDecision.REVIEW

    # Rule 6: New recipient high-value step-up challenge
    if (
        decision == RiskDecision.ALLOW
        and destination_wallet_id is not None
        and amount_minor >= 25_000 * scale
    ):
        prior_to_dest = await session.execute(
            select(func.count(LedgerTransaction.id)).where(
                LedgerTransaction.source_wallet_id == wallet.id,
                LedgerTransaction.destination_wallet_id == destination_wallet_id,
                LedgerTransaction.status == TransactionStatus.SUCCEEDED.value,
            )
        )
        if int(prior_to_dest.scalar_one()) == 0:
            reason_codes.append("FIRST_TIME_RECIPIENT_HIGH_AMOUNT")
            score = max(score, 50)
            decision = RiskDecision.REQUIRE_STEP_UP_AUTH

    # Rule 7: Unusual amount anomaly vs historical average
    if decision == RiskDecision.ALLOW and amount_minor >= 10_000 * scale:
        avg_res = await session.execute(
            select(
                func.count(LedgerTransaction.id),
                func.coalesce(func.avg(LedgerTransaction.amount_minor), 0),
            ).where(
                LedgerTransaction.source_wallet_id == wallet.id,
                LedgerTransaction.status == TransactionStatus.SUCCEEDED.value,
            )
        )
        tx_count, avg_amt = avg_res.one()
        avg_dec = Decimal(str(avg_amt))
        if int(tx_count) >= 5 and avg_dec > Decimal("0") and Decimal(amount_minor) > avg_dec * Decimal("5"):
            reason_codes.append("UNUSUAL_AMOUNT_ANOMALY")
            score = max(score, 60)
            decision = RiskDecision.REQUIRE_STEP_UP_AUTH

    if decision == RiskDecision.REQUIRE_STEP_UP_AUTH and step_up_verified:
        reason_codes.append("STEP_UP_VERIFIED")
        decision = RiskDecision.ALLOW

    if enforce and decision == RiskDecision.ALLOW and limits is not None:
        limits.daily_spent_minor += amount_minor
        limits.monthly_spent_minor += amount_minor

    if not reason_codes:
        reason_codes.append("ALL_RULES_PASSED")

    meta: dict[str, Any] = {
        "step_up_verified": step_up_verified,
        "destination_wallet_id": str(destination_wallet_id) if destination_wallet_id else None,
        "request_id": request_id_ctx.get("-"),
        "rule_version": "risk-v2",
        "limit_policy_version": 1,
    }
    RISK_DECISIONS_TOTAL.labels(decision=decision.value, operation=operation).inc()

    if enforce and decision != RiskDecision.ALLOW:
        # Persist rejected/challenged/review assessment in an independent committed transaction
        # so an outer financial rollback never erases security/fraud decision audit evidence.
        assessment_id = uuid.uuid4()
        async with get_session_factory()() as audit_sess:
            audit_row = RiskAssessment(
                id=assessment_id,
                user_id=user_id,
                wallet_id=wallet.id,
                operation=operation,
                amount_minor=amount_minor,
                currency=spec.code,
                decision=decision.value,
                rule_version="risk-v2",
                limit_policy_version=1,
                risk_score=score,
                reason_codes=reason_codes,
                metadata_json=meta,
            )
            audit_sess.add(audit_row)
            await audit_sess.commit()

        raise RiskRejectedError(
            code=f"RISK_{decision.value}",
            message=(
                "Additional step-up authentication required for this transaction."
                if decision == RiskDecision.REQUIRE_STEP_UP_AUTH
                else f"Transaction blocked by risk policy ({', '.join(reason_codes)})."
            ),
            decision=decision.value,
            reason_codes=reason_codes,
            assessment_id=str(assessment_id),
        )

    assessment = RiskAssessment(
        user_id=user_id,
        wallet_id=wallet.id,
        operation=operation,
        amount_minor=amount_minor,
        currency=spec.code,
        decision=decision.value,
        rule_version="risk-v2",
        limit_policy_version=1,
        risk_score=score,
        reason_codes=reason_codes,
        metadata_json=meta,
    )
    session.add(assessment)
    await session.flush()

    return RiskResult(
        assessment=assessment,
        decision=decision,
        reason_codes=reason_codes,
        risk_score=score,
    )
