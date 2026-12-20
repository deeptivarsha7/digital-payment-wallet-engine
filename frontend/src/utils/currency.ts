export interface CurrencySpec {
  code: string;
  minorUnitDigits: number;
  symbol: string;
  name: string;
}

export const SUPPORTED_CURRENCIES: Record<string, CurrencySpec> = {
  INR: { code: "INR", minorUnitDigits: 2, symbol: "₹", name: "Indian Rupee" },
  USD: { code: "USD", minorUnitDigits: 2, symbol: "$", name: "US Dollar" },
  EUR: { code: "EUR", minorUnitDigits: 2, symbol: "€", name: "Euro" },
  GBP: { code: "GBP", minorUnitDigits: 2, symbol: "£", name: "British Pound" },
  SGD: { code: "SGD", minorUnitDigits: 2, symbol: "S$", name: "Singapore Dollar" },
  AED: { code: "AED", minorUnitDigits: 2, symbol: "د.إ", name: "UAE Dirham" },
  JPY: { code: "JPY", minorUnitDigits: 0, symbol: "¥", name: "Japanese Yen" },
  BHD: { code: "BHD", minorUnitDigits: 3, symbol: "BD", name: "Bahraini Dinar" },
};

/**
 * Deterministic string-based decimal parser converting major currency amounts into
 * integer minor units without IEEE-754 floating-point multiplication drift.
 */
export function toMinor(majorInput: string, currency: string): number {
  const spec = SUPPORTED_CURRENCIES[currency.toUpperCase()];
  const digits = spec ? spec.minorUnitDigits : 2;
  const clean = majorInput.trim();
  if (!/^\d+(\.\d+)?$/.test(clean)) return 0;

  const [wholePart, fracPart = ""] = clean.split(".");
  if (fracPart.length > digits) {
    // Reject overly precise inputs rather than silently rounding up/down
    const extra = fracPart.slice(digits);
    if (!/^0*$/.test(extra)) return 0;
  }
  const paddedFrac = fracPart.slice(0, digits).padEnd(digits, "0");
  const combined = `${wholePart}${paddedFrac}`.replace(/^0+/, "") || "0";
  const result = Number.parseInt(combined, 10);
  if (!Number.isSafeInteger(result) || result <= 0) return 0;
  return result;
}

export function formatMinorSimple(minor: number, currency: string): string {
  const code = currency.toUpperCase();
  const spec = SUPPORTED_CURRENCIES[code];
  const digits = spec ? spec.minorUnitDigits : 2;
  const symbol = spec ? spec.symbol : `${code} `;
  const val = minor / Math.pow(10, digits);
  return `${symbol}${val.toLocaleString(undefined, {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })}`;
}
