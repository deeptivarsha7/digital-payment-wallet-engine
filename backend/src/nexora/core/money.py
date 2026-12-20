from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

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
