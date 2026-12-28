import uuid
from typing import Any

from pydantic import BaseModel, Field

from nexora.core.enums import KycTier, UserRole, WalletStatus
from nexora.core.money import StrictMoneyMinor, StrictNonNegMoneyMinor


class UpdateWalletStatusBody(BaseModel):
    status: WalletStatus
    reason: str = Field(min_length=3, max_length=255)


class AdminUpdateLimitsBody(BaseModel):
    per_transaction_limit_minor: StrictMoneyMinor
    daily_limit_minor: StrictMoneyMinor
    monthly_limit_minor: StrictMoneyMinor
    require_step_up_above_minor: StrictNonNegMoneyMinor


class UpdateUserRoleBody(BaseModel):
    role: UserRole
    reason: str = Field(min_length=3, max_length=255)


class UpdateUserKycBody(BaseModel):
    kyc_tier: KycTier
    reason: str = Field(min_length=3, max_length=255)


class CreateAdminApprovalBody(BaseModel):
    action: str = Field(
        pattern="^(TRANSACTION_REVERSE|HIGH_VALUE_REFUND|WALLET_LIMITS_UPDATE|ROLE_CHANGE|MANUAL_ADJUSTMENT|WALLET_UNFREEZE|FEE_POLICY_UPDATE|CONFIG_ROLLBACK|PROVIDER_SECRET_ROTATE)$"
    )
    target_type: str = Field(min_length=2, max_length=32)
    target_id: str = Field(min_length=4, max_length=128)
    payload: dict[str, Any] = Field(default_factory=dict)
    reason: str = Field(min_length=3, max_length=255)


class DecideAdminApprovalBody(BaseModel):
    decision: str = Field(pattern="^(APPROVE|REJECT)$")
    note: str = Field(min_length=3, max_length=255)


class ResolveDisputeBody(BaseModel):
    resolution: str = Field(pattern="^(UNDER_REVIEW|RESOLVED_REFUNDED|RESOLVED_REJECTED|CLOSED)$")
    resolution_note: str = Field(min_length=3, max_length=500)
    refund_amount_minor: StrictMoneyMinor | None = None


class ResolveDiscrepancyBody(BaseModel):
    action: str = Field(pattern="^(RECOVER|IGNORE|ESCALATE)$")
    note: str = Field(min_length=3, max_length=500)


class ToggleKafkaOutageBody(BaseModel):
    simulate_outage: bool


class UpdateMerchantStatusBody(BaseModel):
    status: str = Field(pattern="^(ACTIVE|SUSPENDED)$")
    reason: str = Field(min_length=3, max_length=255)


class ReverseTransactionBody(BaseModel):
    reason: str = Field(min_length=3, max_length=255)


class ReviewRiskBody(BaseModel):
    review_note: str = Field(min_length=3, max_length=255)


class AssignDiscrepancyBody(BaseModel):
    assigned_to_user_id: uuid.UUID | None = None
    severity: str | None = Field(default=None, pattern="^(LOW|MEDIUM|HIGH|CRITICAL)$")


class CreateFeePolicyBody(BaseModel):
    operation_type: str = Field(pattern="^(MERCHANT_PAYMENT|WITHDRAWAL|FX_SELL|TRANSFER)$")
    currency: str = Field(default="INR", min_length=3, max_length=3)
    flat_fee_minor: StrictNonNegMoneyMinor = 0
    fee_bps: int = Field(default=0, ge=0, le=2500)
    min_fee_minor: StrictNonNegMoneyMinor = 0
    max_fee_minor: StrictNonNegMoneyMinor | None = None
    description: str = Field(default="Standard fee policy", min_length=3, max_length=255)


class RollbackFeePolicyBody(BaseModel):
    operation_type: str = Field(pattern="^(MERCHANT_PAYMENT|WITHDRAWAL|FX_SELL|TRANSFER)$")
    currency: str = Field(default="INR", min_length=3, max_length=3)
    target_version: int = Field(ge=1)
    reason: str = Field(min_length=3, max_length=255)
