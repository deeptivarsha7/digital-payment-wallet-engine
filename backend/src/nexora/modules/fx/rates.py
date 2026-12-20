"""Deterministic mid-market FX reference rates and Decimal conversion math (zero floating-point)."""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from nexora.core.exceptions import ValidationError
from nexora.core.money import SUPPORTED_CURRENCIES, validate_currency, validate_positive_minor

# Reference units per 1 USD (major currency units) for deterministic multi-currency conversion.
USD_REFERENCE_RATES: dict[str, Decimal] = {
    "USD": Decimal("1.0000"),
    "INR": Decimal("85.2000"),
    "EUR": Decimal("0.9200"),
    "GBP": Decimal("0.7900"),
    "SGD": Decimal("1.3400"),
    "AED": Decimal("3.6725"),
    "JPY": Decimal("154.5000"),
    "BHD": Decimal("0.3760"),
}

DEFAULT_FX_FEE_BPS = 35  # 0.35% transparent FX spread/fee


@dataclass(frozen=True)
class FxCalculation:
    source_currency: str
    target_currency: str
    gross_source_minor: int
    fee_minor: int
    net_source_minor: int
    target_amount_minor: int
    exchange_rate: Decimal
    fee_bps: int


def get_mid_market_rate(source_currency: str, target_currency: str) -> Decimal:
    """Return exact Decimal exchange rate (1 major unit of source -> target major units)."""
    src = validate_currency(source_currency)
    tgt = validate_currency(target_currency)
    if src.code == tgt.code:
        return Decimal("1.00000000")
    src_per_usd = USD_REFERENCE_RATES[src.code]
    tgt_per_usd = USD_REFERENCE_RATES[tgt.code]
    return (tgt_per_usd / src_per_usd).quantize(Decimal("0.00000001"), rounding=ROUND_HALF_UP)


def calculate_fx_conversion(
    *,
    source_currency: str,
    target_currency: str,
    gross_source_minor: int,
    fee_bps: int = DEFAULT_FX_FEE_BPS,
) -> FxCalculation:
    """Compute exact minor-unit FX fee, net converted principal, and target minor amount."""
    src = validate_currency(source_currency)
    tgt = validate_currency(target_currency)
    validate_positive_minor(gross_source_minor)

    if src.code == tgt.code:
        raise ValidationError("FX_SAME_CURRENCY", "Source and destination currencies must be different.")

    fee_minor = int(
        (Decimal(gross_source_minor) * Decimal(fee_bps) / Decimal(10000)).quantize(
            Decimal("1"), rounding=ROUND_HALF_UP
        )
    )
    if fee_minor >= gross_source_minor:
        fee_minor = 0
    net_source_minor = gross_source_minor - fee_minor
    if net_source_minor <= 0:
        raise ValidationError("FX_AMOUNT_TOO_SMALL", "Amount is too small after fee calculation.")

    rate = get_mid_market_rate(src.code, tgt.code)
    net_major = Decimal(net_source_minor) / (Decimal(10) ** src.minor_unit_digits)
    target_major = net_major * rate
    target_minor = int(
        (target_major * (Decimal(10) ** tgt.minor_unit_digits)).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    )
    if target_minor <= 0:
        raise ValidationError(
            "FX_AMOUNT_TOO_SMALL",
            f"Amount converts to less than 1 minor unit of {tgt.code}. Increase source amount.",
        )
    validate_positive_minor(target_minor)

    return FxCalculation(
        source_currency=src.code,
        target_currency=tgt.code,
        gross_source_minor=gross_source_minor,
        fee_minor=fee_minor,
        net_source_minor=net_source_minor,
        target_amount_minor=target_minor,
        exchange_rate=rate,
        fee_bps=fee_bps,
    )


def convert_minor_at_mid(amount_minor: int, source_currency: str, target_currency: str) -> int:
    """Zero-fee mid-market valuation conversion for portfolio net-worth aggregation."""
    src = validate_currency(source_currency)
    tgt = validate_currency(target_currency)
    if amount_minor == 0 or src.code == tgt.code:
        return amount_minor
    rate = get_mid_market_rate(src.code, tgt.code)
    major = Decimal(amount_minor) / (Decimal(10) ** src.minor_unit_digits)
    converted = (major * rate * (Decimal(10) ** tgt.minor_unit_digits)).quantize(
        Decimal("1"), rounding=ROUND_HALF_UP
    )
    return int(converted)


def get_rate_board(base_currency: str = "INR") -> list[dict[str, str | int]]:
    base = validate_currency(base_currency)
    board: list[dict[str, str | int]] = []
    for code, spec in SUPPORTED_CURRENCIES.items():
        if code == base.code:
            continue
        rate = get_mid_market_rate(base.code, code)
        inverse = get_mid_market_rate(code, base.code)
        board.append(
            {
                "currency": code,
                "name": spec.name,
                "symbol": spec.symbol,
                "minor_unit_digits": spec.minor_unit_digits,
                "rate_from_base": f"{rate:.6f}",
                "inverse_to_base": f"{inverse:.4f}",
            }
        )
    return board
