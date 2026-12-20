# NexaPay (Nexora Engine) — Financial Accounting Invariants

All financial invariants are enforced at **both** the domain service boundary (`nexora.modules.ledger`) and PostgreSQL database constraints/triggers (`nexora.core.db_triggers`, Alembic `0001`–`0004`).

## 1. Zero-Sum Double-Entry & Header Reconciliation
Every transaction in `ledger_transactions` generates immutable rows in `ledger_entries`:
- **Balanced Legs**: $\sum \text{DEBIT} = \sum \text{CREDIT}$ per `transaction_id`, sharing one ISO-4217 currency (`CHECK currency IN ('INR','USD','EUR','GBP','SGD','AED','JPY','BHD')`).
- **Header-to-Leg Matching (`PostingTemplate` + Trigger)**:
  - Domain layer (`validate_posting_template` in `modules/ledger/invariants.py`) verifies leg count, account types, wallet ownership, non-zero positive `amount_minor` (`<= 10^14`), non-negative `fee_minor`, and `total_debit == total_credit == amount_minor + fee_minor` for every supported `tx_type` (`FUNDING`, `TRANSFER`, `WITHDRAWAL`, `MERCHANT_PAYMENT`, `MERCHANT_SETTLEMENT`, `REFUND`/`REVERSAL`).
  - PostgreSQL commit trigger `fn_verify_balanced_ledger_tx` independently verifies that `v_debits >= v_tx_amount + v_tx_fee` and `(v_debits % (v_tx_amount + v_tx_fee)) == 0`, strictly requiring `v_debits = v_tx_amount + v_tx_fee` for all single-phase transactions (`v_tx_type <> 'WITHDRAWAL'`).
- **No Empty Posted Transactions**: `trg_verify_posted_tx_has_entries` forbids committing `SUCCEEDED`, `PARTIALLY_REFUNDED`, `REFUNDED`, or `REVERSED` rows without at least 2 balanced ledger entries.

## 2. Normal-Balance Model & Projection Integrity
- `WALLET_AVAILABLE` and `WALLET_HELD` are `LIABILITY` / `CREDIT`-normal (`balance = SUM(CREDIT) - SUM(DEBIT) >= 0`).
- `SYSTEM_EXTERNAL_FUNDING`, `SYSTEM_EXTERNAL_WITHDRAWAL`, and `SYSTEM_SETTLEMENT_CLEARING` (`:S0..:S7`) are `ASSET` / `DEBIT`-normal (`balance = SUM(DEBIT) - SUM(CREDIT)`).
- Composite FK `fk_wb_account_currency` guarantees `(account_id, currency)` in `wallet_balances` matches `ledger_accounts (id, currency)`, and `trg_verify_wb_ownership` guarantees `wallet_id` matches the backing `ledger_accounts` row.

## 3. Serialization Protocol (`READ COMMITTED` + Deterministic Locks)
Conflicting mutations serialize safely without claiming global `SERIALIZABLE` isolation:
1. Acquire atomic PostgreSQL idempotency slot (`INSERT ... ON CONFLICT DO NOTHING`, `90`-day retention for financial mutations; `24`-hour for standard mutations).
2. Lock `TransactionLimit` row (`FOR UPDATE`) before evaluating daily/monthly spend.
3. Lock participating `wallet_balances` rows in strictly ascending `account_id` order (`FOR UPDATE`) with bounded retry on SQLSTATE `40P01` / `40001`.
4. Reject `FROZEN`/`SUSPENDED`/`CLOSED` source or destination wallets (`409`).
5. Validate non-negative customer balance (`409 INSUFFICIENT_FUNDS`), write entries/projections/outbox atomically, and commit.

## 4. Append-Only Immutability & Concurrency Partial Indexes
- `ledger_entries` & `audit_logs` enforce `BEFORE UPDATE OR DELETE` and `BEFORE TRUNCATE` triggers plus `REVOKE UPDATE, DELETE, TRUNCATE ... FROM PUBLIC`.
- Partial unique index `uq_open_dispute_per_tx` enforces at most one `OPEN`/`UNDER_REVIEW` dispute per transaction under concurrency (`409 DISPUTE_ALREADY_OPEN`).
- Partial unique index `uq_open_recon_discrepancy` deduplicates concurrent `OPEN` reconciliation discrepancies.

## 5. Simulator & Scope Disclosure
The built-in `SimulatorProviderAdapter` (`modules/provider_sim`) implements the `PaymentProviderAdapter` protocol (`modules/provider_sim/base.py`) to simulate funding/withdrawal settlement, duplicates, timeouts, and `UNKNOWN` ambiguity deterministically for testing and portfolio evaluation. No live banking rails, card networks, PCI-DSS compliance, or real-money settlement are claimed.
