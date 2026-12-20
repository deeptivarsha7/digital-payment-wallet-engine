from typing import Any


class NexoraError(Exception):
    """Base structured domain exception for Nexora Wallet."""

    def __init__(
        self,
        code: str,
        message: str,
        status_code: int = 400,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details or {}


class ValidationError(NexoraError):
    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(code=code, message=message, status_code=422, details=details)


class AuthenticationError(NexoraError):
    def __init__(
        self,
        code: str = "AUTHENTICATION_FAILED",
        message: str = "Authentication credentials are invalid or expired.",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(code=code, message=message, status_code=401, details=details)


class AuthorizationError(NexoraError):
    def __init__(
        self,
        code: str = "FORBIDDEN",
        message: str = "You do not have permission to perform this action.",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(code=code, message=message, status_code=403, details=details)


class NotFoundError(NexoraError):
    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(code=code, message=message, status_code=404, details=details)


class ConflictError(NexoraError):
    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(code=code, message=message, status_code=409, details=details)


class InsufficientFundsError(NexoraError):
    def __init__(self, available_minor: int, requested_minor: int, currency: str) -> None:
        super().__init__(
            code="INSUFFICIENT_FUNDS",
            message="Available wallet balance is insufficient for this operation.",
            status_code=409,
            details={
                "available_minor": available_minor,
                "requested_minor": requested_minor,
                "currency": currency,
            },
        )


class RateLimitExceededError(NexoraError):
    def __init__(self, retry_after_seconds: int = 60) -> None:
        super().__init__(
            code="RATE_LIMIT_EXCEEDED",
            message="Too many requests. Please slow down and try again.",
            status_code=429,
            details={"retry_after_seconds": retry_after_seconds},
        )


class RiskRejectedError(NexoraError):
    def __init__(
        self,
        code: str,
        message: str,
        decision: str,
        reason_codes: list[str],
        assessment_id: str | None = None,
    ) -> None:
        status = 403 if decision in ("REJECT", "REVIEW") else 428
        super().__init__(
            code=code,
            message=message,
            status_code=status,
            details={
                "decision": decision,
                "reason_codes": reason_codes,
                "assessment_id": assessment_id,
            },
        )


class LedgerInvariantError(NexoraError):
    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(
            code="LEDGER_INVARIANT_VIOLATION",
            message=message,
            status_code=500,
            details=details,
        )


class StateTransitionError(NexoraError):
    def __init__(self, current_status: str, target_status: str) -> None:
        super().__init__(
            code="INVALID_STATE_TRANSITION",
            message=f"Cannot transition transaction from '{current_status}' to '{target_status}'.",
            status_code=409,
            details={"current_status": current_status, "target_status": target_status},
        )


class ServiceUnavailableError(NexoraError):
    def __init__(
        self,
        code: str = "SERVICE_UNAVAILABLE",
        message: str = "Required security dependency temporarily unavailable.",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            code=code,
            message=message,
            status_code=503,
            details=details,
        )
