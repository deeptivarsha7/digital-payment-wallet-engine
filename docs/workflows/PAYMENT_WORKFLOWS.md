# NexaPay (Nexora Engine) — Payment Workflows & Failure Scenarios

## 1. Atomic Peer-to-Peer Transfer (`POST /api/v1/transfers`)
1. Validate positive integer `amount_minor`, currency code, sender != recipient, active user/wallets.
2. Reserve PostgreSQL idempotency scope atomically via `INSERT INTO idempotency_records ... ON CONFLICT DO NOTHING` (`UNIQUE(user_id, operation, idempotency_key)` + canonical SHA-256 request hash):
   - Replay with matching payload -> return cached response (`idempotent_replay=true`).
   - Reuse with different payload -> reject `422 IDEMPOTENCY_PAYLOAD_MISMATCH`.
3. Evaluate deterministic Risk Engine (`ALLOW`, `REQUIRE_STEP_UP_AUTH` -> `428`, `REVIEW`, `REJECT`) after locking `TransactionLimit FOR UPDATE` so concurrent requests cannot race past daily or monthly spending limits. Blocked/challenged `RiskAssessment` rows commit in an isolated audit session so financial rollbacks never erase risk evidence.
4. Lock `wallet_balances` rows in deterministic ascending `account_id` order (`SELECT ... FOR UPDATE`), confirm both source and destination wallets are `ACTIVE`, and retry boundedly on SQLSTATE `40P01` / `40001`.
5. Validate `PostingTemplate` invariants (`modules/ledger/invariants.py`) ensuring balanced legs reconcile strictly with header `amount_minor + fee_minor` and match per-transaction-type rules.
6. Verify non-negative available balance (`InsufficientFundsError` `409` if insufficient), insert `ledger_transactions`, `transaction_state_history`, `ledger_entries`, update `wallet_balances`, and append `TRANSFER_COMPLETED` to `outbox_events` in one ACID commit (`READ COMMITTED`).
7. PostgreSQL deferred constraint triggers verify $\sum \text{DEBIT} = \sum \text{CREDIT}$, header-to-leg amount reconciliation, currency/ownership matching (`fk_wb_account_currency` + `trg_verify_wb_ownership`), overflow upper bounds (`<= 10^14`), and zero empty posted transactions at commit. WebSocket notifications dispatch strictly **after** PostgreSQL commit succeeds.

## 2. Withdrawals with Holds (`POST /api/v1/withdrawals`)
- Step 1 (Reserve): Debit `WALLET_AVAILABLE`, credit `WALLET_HELD`, insert `transaction_holds(status='ACTIVE')`.
- Step 2 (Provider Settlement using sharded clearing accounts `:S0..:S7`):
  - `SUCCEEDED` signed webhook (matching timestamp window, `HMAC-SHA256`, `amount_minor`, and `currency`) -> debit `WALLET_HELD`, credit `SYSTEM_EXTERNAL_WITHDRAWAL:S*`, mark hold `CAPTURED`.
  - `FAILED` signed webhook -> debit `WALLET_HELD`, credit `WALLET_AVAILABLE`, mark hold `RELEASED`.
  - `TIMEOUT` / `UNKNOWN` -> transaction remains `UNKNOWN` with `ACTIVE` hold until webhook or Reconciliation Engine resolves it safely.
  - Amount/currency mismatch -> persisted in `webhook_events` as `REJECTED_AMOUNT_MISMATCH` and rejected with HTTP `409` without altering balances.

## 3. Reconciliation & Controlled Recovery
1. Compares external `provider_transactions` against internal `ledger_transactions` (`FUNDING`, `WITHDRAWAL`) and classifies `MATCHED`, `STATUS_MISMATCH`, `AMOUNT_MISMATCH`, `MISSING_INTERNAL`, `MISSING_PROVIDER`.
2. Executes internal ledger audit checks across every currency & account:
   - Global per-currency `SUM(DEBIT) == SUM(CREDIT)`.
   - Zero unbalanced transactions (`COUNT(*) >= 2` and debits == credits).
   - `wallet_balances.balance_minor` projection vs recomputed `ledger_entries` respecting `normal_balance` (`DEBIT` for `ASSET`, `CREDIT` for `LIABILITY`/`REVENUE`/`EQUITY`).
   - Zero negative user wallet balances (`wallet_id IS NOT NULL AND balance_minor < 0`).
3. Controlled recovery requires matching amount/currency and terminal provider evidence before posting the missing double-entry settlement or hold capture/release.

## 4. Refunds & Admin Reversals (`POST /api/v1/refunds`, `POST /api/v1/admin/transactions/{id}/reverse`)
- Compensating double-entry entries debit recipient `WALLET_AVAILABLE` and credit payer `WALLET_AVAILABLE` without editing existing ledger rows.
- Original `ledger_transactions` row locks `FOR UPDATE` so concurrent refunds cannot exceed `amount_minor - refunded_amount_minor`.
- **Spent-Money Policy**: Because user wallets enforce `allow_negative = false` (`CHECK balance_minor >= 0`), reversing after the recipient has already spent the funds rejects with **HTTP 409 (`INSUFFICIENT_FUNDS`)** and writes `ADMIN_REVERSAL_REJECTED_INSUFFICIENT_FUNDS` to `audit_logs`.
