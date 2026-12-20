from pydantic import BaseModel, Field

from nexora.core.enums import UserRole, WalletStatus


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
