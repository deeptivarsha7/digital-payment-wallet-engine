import React from "react";

export const StatusBadge: React.FC<{ status: string }> = ({ status }) => {
  const s = (status || "").toUpperCase();
  let cls = "badge-neutral";
  if (
    [
      "SUCCEEDED",
      "ACTIVE",
      "ACCEPTED",
      "PUBLISHED",
      "ALLOW",
      "RESOLVED_RECOVERED",
      "RESOLVED_REFUNDED",
      "CAPTURED",
      "MATCHED",
      "COMPLETED",
      "HEALTHY",
    ].includes(s)
  ) {
    cls = "badge-success";
  } else if (
    [
      "PENDING",
      "PROCESSING",
      "RETRYING",
      "PARTIALLY_REFUNDED",
      "UNDER_REVIEW",
      "REQUIRE_STEP_UP_AUTH",
      "REVIEW",
      "PAUSED",
      "UNKNOWN",
      "OPEN",
      "RESOLVED_ESCALATED",
    ].includes(s)
  ) {
    cls = "badge-warning";
  } else if (
    [
      "FAILED",
      "FROZEN",
      "SUSPENDED",
      "REJECT",
      "REJECTED",
      "POISON",
      "LOCKED",
      "DISPUTED",
      "STATUS_MISMATCH",
      "AMOUNT_MISMATCH",
      "MISSING_PROVIDER",
      "MISSING_INTERNAL",
      "DISCREPANCY_FOUND",
      "LEDGER_MISMATCH",
    ].includes(s)
  ) {
    cls = "badge-danger";
  } else if (["REFUNDED", "RELEASED", "REVERSED", "LOCAL_EVENT_BUS", "KAFKA"].includes(s)) {
    cls = "badge-info";
  } else if (["RESOLVED_IGNORED", "EXPIRED", "CANCELLED"].includes(s)) {
    cls = "badge-neutral";
  }
  return <span className={`badge ${cls}`}>{s}</span>;
};

export function toMinor(majorInput: string, currency: string): number {
  const digits = ["JPY", "KRW"].includes(currency.toUpperCase()) ? 0 : ["BHD", "KWD"].includes(currency.toUpperCase()) ? 3 : 2;
  const parsed = Number(majorInput);
  if (!Number.isFinite(parsed) || parsed <= 0) return 0;
  return Math.round(parsed * Math.pow(10, digits));
}

export function formatMinorSimple(minor: number, currency: string): string {
  const symbols: Record<string, string> = {
    INR: "₹",
    USD: "$",
    EUR: "€",
    GBP: "£",
    SGD: "S$",
    AED: "د.إ",
    JPY: "¥",
    BHD: "BD ",
  };
  const digits = ["JPY", "KRW"].includes(currency) ? 0 : ["BHD", "KWD"].includes(currency) ? 3 : 2;
  const val = minor / Math.pow(10, digits);
  return `${symbols[currency] || currency + " "}${val.toLocaleString(undefined, {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })}`;
}
