from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Annotated, Any

from pydantic import BeforeValidator

from nexora.core.exceptions import ValidationError


@dataclass(frozen=True)
class CurrencySpec:
    code: str
    minor_unit_digits: int
    symbol: str
    name: str


SUPPORTED_CURRENCIES: dict[str, CurrencySpec] = {
    "INR": CurrencySpec(code="INR", minor_unit_digits=2, symbol="₹", name="Indian Rupee"),
    "USD": CurrencySpec(code="USD", minor_unit_digits=2, symbol="$", name="US Dollar"),
    "EUR": CurrencySpec(code="EUR", minor_unit_digits=2, symbol="€", name="Euro"),
    "GBP": CurrencySpec(code="GBP", minor_unit_digits=2, symbol="£", name="British Pound"),
    "SGD": CurrencySpec(code="SGD", minor_unit_digits=2, symbol="S$", name="Singapore Dollar"),
    "AED": CurrencySpec(code="AED", minor_unit_digits=2, symbol="د.إ", name="UAE Dirham"),
    "JPY": CurrencySpec(code="JPY", minor_unit_digits=0, symbol="¥", name="Japanese Yen"),
    "BHD": CurrencySpec(code="BHD", minor_unit_digits=3, symbol="BD", name="Bahraini Dinar"),
}


def validate_strict_minor_value(value: Any) -> int:
    """Reject JSON floats/booleans so binary floating-point values never enter the financial domain."""
    if isinstance(value, bool) or isinstance(value, float):
        raise ValueError("Floating-point and boolean monetary values are forbidden; supply integer minor units.")
    if isinstance(value, int):
        if value <= 0:
            raise ValueError("Amount minor units must be strictly greater than zero.")
        if value > 10**14:
            raise ValueError("Amount exceeds maximum allowed single operation limit.")
        return value
    if isinstance(value, str) and value.strip().isdigit():
        parsed = int(value.strip())
        if parsed <= 0 or parsed > 10**14:
            raise ValueError("Amount minor units must be within 1..10^14.")
        return parsed
    raise ValueError("Amount must be a positive integer in minor units.")


def validate_strict_non_neg_minor(value: Any) -> int:
    """Strict integer validator allowing zero (for thresholds/flat fees), rejecting binary floats."""
    if isinstance(value, bool) or isinstance(value, float):
        raise ValueError("Floating-point and boolean monetary values are forbidden.")
    if isinstance(value, int):
        if value < 0 or value > 10**14:
            raise ValueError("Amount minor units must be between 0 and 10^14.")
        return value
    raise ValueError("Amount must be a non-negative integer in minor units.")


StrictMoneyMinor = Annotated[int, BeforeValidator(validate_strict_minor_value)]
StrictNonNegMoneyMinor = Annotated[int, BeforeValidator(validate_strict_non_neg_minor)]


def resolve_minor_from_input(
    amount_minor: int | None,
    amount_major: str | None,
    currency: str,
) -> int:
    """Resolve explicit integer `amount_minor` or decimal string `amount` (forbidding binary floats)."""
    if amount_minor is not None and amount_major is not None:
        raise ValidationError(
            "AMBIGUOUS_AMOUNT",
            "Provide either integer amount_minor or decimal string amount, not both.",
        )
    if amount_minor is not None:
        return validate_positive_minor(amount_minor)
    if amount_major is not None:
        if isinstance(amount_major, (float, bool)):
            raise ValidationError("INVALID_AMOUNT", "Floating-point monetary amounts are forbidden.")
        return parse_major_to_minor(str(amount_major), currency)
    raise ValidationError("AMOUNT_REQUIRED", "Specify amount_minor or decimal amount.")


def validate_currency(currency: str) -> CurrencySpec:
    """Validate and return CurrencySpec for an ISO currency code."""
    normalized = currency.strip().upper()
    spec = SUPPORTED_CURRENCIES.get(normalized)
    if spec is None:
        raise ValidationError(
            code="UNSUPPORTED_CURRENCY",
            message=f"Currency '{currency}' is not supported.",
            details={"supported_currencies": sorted(SUPPORTED_CURRENCIES.keys())},
        )
    return spec


def validate_positive_minor(amount_minor: int) -> int:
    """Ensure integer minor amount is strictly positive and within safe BIGINT range."""
    if not isinstance(amount_minor, int) or isinstance(amount_minor, bool):
        raise ValidationError("INVALID_AMOUNT", "Amount must be an integer in minor units.")
    if amount_minor <= 0:
        raise ValidationError("INVALID_AMOUNT", "Amount must be strictly greater than zero.")
    if amount_minor > 10**14:
        raise ValidationError("AMOUNT_TOO_LARGE", "Amount exceeds maximum allowed single operation limit.")
    return amount_minor


def format_minor(amount_minor: int, currency: str) -> str:
    """Format minor units deterministically using Decimal (never floating-point)."""
    spec = validate_currency(currency)
    scale = Decimal(10) ** spec.minor_unit_digits
    major = (Decimal(amount_minor) / scale).quantize(
        Decimal(1) / scale if spec.minor_unit_digits > 0 else Decimal("1"),
        rounding=ROUND_HALF_UP,
    )
    return f"{spec.symbol}{major:,.{spec.minor_unit_digits}f}"


def parse_major_to_minor(major_value: str | Decimal, currency: str) -> int:
    """Parse exact major currency string/Decimal into integer minor units."""
    spec = validate_currency(currency)
    try:
        dec = Decimal(str(major_value).strip())
    except (InvalidOperation, ValueError) as exc:
        raise ValidationError("INVALID_AMOUNT", f"Invalid decimal amount '{major_value}'.") from exc
    if not dec.is_finite() or dec <= 0:
        raise ValidationError("INVALID_AMOUNT", "Amount must be finite and greater than zero.")
    factor = Decimal(10) ** spec.minor_unit_digits
    scaled = dec * factor
    if scaled != scaled.to_integral_value():
        raise ValidationError(
            "INVALID_DECIMAL_PRECISION",
            f"Currency {spec.code} supports at most {spec.minor_unit_digits} decimal places.",
        )
    return validate_positive_minor(int(scaled))
