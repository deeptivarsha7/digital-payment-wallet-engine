from typing import Any

from pydantic import BaseModel, Field

from nexora.core.enums import KycTier, UserRole, WalletStatus


class UpdateWalletStatusBody(BaseModel):
    status: WalletStatus
    reason: str = Field(min_length=3, max_length=255)


class AdminUpdateLimitsBody(BaseModel):
    per_transaction_limit_minor: int = Field(gt=0)
    daily_limit_minor: int = Field(gt=0)
    monthly_limit_minor: int = Field(gt=0)
    require_step_up_above_minor: int = Field(ge=0)


class UpdateUserRoleBody(BaseModel):
    role: UserRole
    reason: str = Field(min_length=3, max_length=255)


class UpdateUserKycBody(BaseModel):
    kyc_tier: KycTier
    reason: str = Field(min_length=3, max_length=255)


class CreateAdminApprovalBody(BaseModel):
    action: str = Field(pattern="^(TRANSACTION_REVERSE|WALLET_LIMITS_UPDATE|ROLE_CHANGE)$")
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
    refund_amount_minor: int | None = Field(default=None, gt=0)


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
