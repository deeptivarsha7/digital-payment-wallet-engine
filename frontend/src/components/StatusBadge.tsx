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
      "EXECUTED",
      "VERIFIED",
      "EMAIL_VERIFIED",
      "PHONE_VERIFIED",
      "HEALTHY",
      "PIN_REQUIRED",
      "PIN_SET",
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
      "PIN_NOT_SET",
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
  } else if (["REFUNDED", "RELEASED", "REVERSED", "LOCAL_EVENT_BUS", "KAFKA", "SIMULATED"].includes(s)) {
    cls = "badge-info";
  } else if (["RESOLVED_IGNORED", "EXPIRED", "CANCELLED"].includes(s)) {
    cls = "badge-neutral";
  }
  return <span className={`badge ${cls}`}>{s}</span>;
};

export { formatMinorSimple, parseMajorToMinorStrict, toMinor } from "../utils/currency";
