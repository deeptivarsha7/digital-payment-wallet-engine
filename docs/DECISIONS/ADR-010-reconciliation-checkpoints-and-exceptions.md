# ADR-010: Reconciliation Checkpoints, Discrepancy Triage, and Exception Isolation

## Status
Accepted

## Context
Financial reconciliation must continuously verify both external provider settlement parity and internal double-entry accounting conservation (`SUM(DEBIT) == SUM(CREDIT)` and `wallet_balances` parity). Without durable watermarks, repeated runs either rescan unbounded history or miss late-arriving settlement mismatches. Conversely, rejecting a transaction on risk rules inside the main request transaction rolls back fraud evidence if risk persistence shares the same DB commit.

## Decision
1. **Watermark Checkpoints (`reconciliation_checkpoints`)**: Every completed `run_reconciliation` execution atomically upserts the provider settlement watermark (`last_window_end`, `last_provider_ref`, `last_run_id`), enabling windowed incremental scans and operator visibility via `GET /api/v1/admin/reconciliation/checkpoints`.
2. **Evidence-Gated `UNKNOWN` Recovery (`_validate_provider_evidence`)**: Withdrawals with `TIMEOUT`/`UNAVAILABLE`/`UNKNOWN` outcomes preserve `ACTIVE` wallet holds indefinitely until authoritative terminal evidence matches internal transaction identity, operation type, amount, and currency. Time-based automatic hold release is forbidden.
3. **Discrepancy Triage & Severity Classification**: `reconciliation_discrepancies` records carry computed severity (`LOW`/`MEDIUM`/`HIGH`/`CRITICAL`), partial unique deduplication (`WHERE resolution_status = 'OPEN'`), assignee tracking (`assigned_to_user_id`), and Maker-Checker / step-up gated recovery (`RECOVER`, `ESCALATE`, `IGNORE`).
4. **Independent Exception Persistence**: Rejected or challenged risk evaluations (`REQUIRE_STEP_UP_AUTH`, `REVIEW`, `REJECT`) commit `RiskAssessment` rows (`rule_version`, `limit_policy_version`) in an isolated session before raising `RiskRejectedError`, guaranteeing full security audit telemetry even when payments abort.
5. **MVCC Snapshot Parity Audit**: Internal ledger/projection reconciliation runs inside PostgreSQL `REPEATABLE READ` isolation to avoid false drift across concurrent transfers.

## Consequences
- **Positive**: Operators track verified settlement watermarks, prioritize high-severity mismatches, audit blocked risk decisions deterministically, and recover stuck `UNKNOWN` transactions safely.
- **Trade-Off**: Unconfirmed external payouts remain held until authoritative provider status or explicit manual finance resolution arrives.
