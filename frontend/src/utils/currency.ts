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
export function parseMajorToMinorStrict(majorInput: string, currency: string): number {
  const code = currency.toUpperCase();
  const spec = SUPPORTED_CURRENCIES[code];
  if (!spec) {
    throw new Error(`Unsupported currency: ${currency}`);
  }
  const digits = spec.minorUnitDigits;
  const clean = majorInput.trim();
  if (!/^\d+(\.\d+)?$/.test(clean)) {
    throw new Error(`Invalid monetary format for ${code}`);
  }

  const [wholePart, fracPart = ""] = clean.split(".");
  if (fracPart.length > digits) {
    const extra = fracPart.slice(digits);
    if (!/^0*$/.test(extra)) {
      throw new Error(`Too many decimal places for ${code} (max ${digits})`);
    }
  }
  const paddedFrac = fracPart.slice(0, digits).padEnd(digits, "0");
  const combined = `${wholePart}${paddedFrac}`.replace(/^0+/, "") || "0";
  const result = Number.parseInt(combined, 10);
  if (!Number.isSafeInteger(result) || result <= 0 || result > 100_000_000_000_000) {
    throw new Error(`Amount out of supported integer bounds for ${code}`);
  }
  return result;
}

export function toMinor(majorInput: string, currency: string): number {
  try {
    return parseMajorToMinorStrict(majorInput, currency);
  } catch {
    return 0;
  }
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

export function stepForCurrency(currency: string): string {
  const digits = SUPPORTED_CURRENCIES[currency.toUpperCase()]?.minorUnitDigits ?? 2;
  if (digits === 0) return "1";
  return `0.${"0".repeat(digits - 1)}1`;
}

export function minorToMajorInput(minor: number, currency: string): string {
  const digits = SUPPORTED_CURRENCIES[currency.toUpperCase()]?.minorUnitDigits ?? 2;
  if (digits === 0) return String(minor);
  const val = minor / Math.pow(10, digits);
  return val.toFixed(digits);
}

export const CURRENCY_CODES = Object.keys(SUPPORTED_CURRENCIES);
