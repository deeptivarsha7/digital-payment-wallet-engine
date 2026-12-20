import re

from pydantic import BaseModel, EmailStr, Field, field_validator

_E164_RE = re.compile(r"^\+[1-9]\d{7,14}$")


class RegisterRequest(BaseModel):
    email: EmailStr
    phone: str = Field(min_length=8, max_length=24)
    full_name: str = Field(min_length=2, max_length=150)
    password: str = Field(min_length=8, max_length=128)
    device_name: str = Field(default="Web Browser", max_length=120)
    currency: str = Field(default="INR", min_length=3, max_length=3)

    @field_validator("phone")
    @classmethod
    def _validate_phone(cls, v: str) -> str:
        compact = re.sub(r"[\s()-]", "", v.strip())
        if not _E164_RE.match(compact):
            raise ValueError("Phone number must be a valid E.164 format starting with '+' (e.g. +919876543210).")
        return compact


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)
    totp_code: str | None = Field(default=None, min_length=6, max_length=12)
    recovery_code: str | None = Field(default=None, min_length=6, max_length=16)
    device_name: str = Field(default="Web Browser", max_length=120)


class RefreshRequest(BaseModel):
    refresh_token: str | None = Field(default=None, min_length=10, max_length=256)


class VerifyOtpRequest(BaseModel):
    channel: str = Field(pattern="^(email|phone)$")
    otp: str = Field(min_length=4, max_length=12)


class PasswordResetRequest(BaseModel):
    email: EmailStr


class PasswordResetConfirmRequest(BaseModel):
    email: EmailStr
    reset_token: str = Field(min_length=8, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)


class MfaSetupRequest(BaseModel):
    current_password: str | None = Field(default=None, max_length=128)
    current_totp_code: str | None = Field(default=None, min_length=6, max_length=12)


class MfaVerifyRequest(BaseModel):
    code: str = Field(min_length=6, max_length=12)


class StepUpRequest(BaseModel):
    password: str | None = None
    totp_code: str | None = None
    recovery_code: str | None = None
    pin: str | None = None


class SetupPinRequest(BaseModel):
    pin: str = Field(min_length=4, max_length=6)
    current_password: str | None = Field(default=None, max_length=128)
    current_pin: str | None = Field(default=None, max_length=6)
    enable_for_payments: bool = True


class TogglePinRequirementRequest(BaseModel):
    require_pin_on_payments: bool
    pin: str | None = Field(default=None, max_length=6)
    password: str | None = Field(default=None, max_length=128)
