# ADR-011: Integer Minor-Unit Representation, Strict Validation, and Deterministic Rounding

## Status
Accepted

## Context
Financial systems that accept or compute monetary values using IEEE-754 binary floating-point numbers (`float` / JavaScript `Number` fractions) suffer representation drift (e.g., `0.1 + 0.2 != 0.3`), subtle rounding leakage, and ambiguous minor-unit scaling across currencies with different decimal exponents (`JPY` uses `0` decimal digits, `INR`/`USD` use `2`, and `BHD` uses `3`). In addition, JSON parsing in dynamically typed request paths can accidentally coerce `bool` values (`isinstance(True, int)`) or binary floats into integer fields.

## Decision
1. **PostgreSQL `BIGINT` Minor Units Exclusively**: Every ledger entry, posting batch, wallet balance projection, hold, FX quote, fee policy, and limit counter stores monetary amounts strictly as 64-bit integer minor units (`BIGINT`) paired with explicit `CHAR(3)` ISO currency codes (`money.CURRENCY_SPECS`).
2. **Strict Pydantic Type Guards (`StrictMoneyMinor`, `resolve_minor_from_input`)**:
   - Reject `bool` and `float` inputs (`isinstance(v, (bool, float))`) on `*_minor` fields at API boundary validation (`422 ValidationError`).
   - Parse decimal string `amount` fields using `decimal.Decimal` with `InvalidOperation` / `NaN` / `Infinity` rejection, exact minor-exponent verification (e.g., `10.125` rejected for `INR`, `10.5` rejected for `JPY`, `10.125` accepted for `BHD`), and centralized ceiling caps (`MAX_TX_AMOUNT_MINOR = 10^14`).
3. **Deterministic Conserving Distribution for Splits & FX**:
   - Uneven bill splits (`divmod(total_minor, n)`) distribute remainder minor units deterministically (`1` minor unit per earliest participant) so `SUM(participant_shares) == total_minor` with zero lost or created paise/cents.
   - FX quotes compute fee (`ROUND_HALF_UP` clamped `[min_fee, max_fee]`) and target minor output (`ROUND_HALF_EVEN` / Banker's rounding) strictly in `Decimal` before locking an immutable quote row.

## Consequences
- **Positive**: Zero binary floating-point rounding drift across any currency, exact auditability in `ledger_entries`, and guaranteed conservation across FX conversions and N-way splits.
- **Trade-Off**: UI and API integrations targeting decimal amounts pass either verified integer `amount_minor` values or canonical decimal strings (`"125.50"`) rather than raw JSON floats.
