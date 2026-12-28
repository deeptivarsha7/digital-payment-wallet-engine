# NexaPay (Nexora Engine) — Financial Accounting Invariants

All financial invariants are enforced at **both** the domain service boundary (`nexora.modules.ledger`) and PostgreSQL database constraints/triggers (`nexora.core.db_triggers`, Alembic `0001`–`0010`).

## 1. Zero-Sum Double-Entry & Header Reconciliation
Every transaction in `ledger_transactions` generates immutable `ledger_posting_batches` and rows in `ledger_entries`:
- **Balanced Legs**: $\sum \text{DEBIT} = \sum \text{CREDIT}$ per `posting_batch_id` and `transaction_id`, sharing one ISO-4217 currency (`CHECK currency IN ('INR','USD','EUR','GBP','SGD','AED','JPY','BHD')`).
- **Strict Input Hygiene (`StrictMoneyMinor`)**: Binary JSON floats and booleans are rejected at Pydantic input parsing (`core/money.py`); clients supply exact positive integers (`amount_minor`) or validated decimal strings (`amount`) matching per-currency precision (`JPY=0`, `BHD=3`, others `2`).
- **Header-to-Batch & Per-Leg Matching (`PostingTemplate` + Triggers)**:
  - Domain layer (`validate_posting_template` in `modules/ledger/invariants.py`) verifies leg count, account types, wallet ownership, `SYSTEM_FEE_REVENUE` allocation, `SYSTEM_ADJUSTMENT` manual adjustment rules, two-step `HOLD` -> `HOLD_CAPTURE` / `HOLD_RELEASE` templates, `related_transaction_id` party consistency, non-zero positive `amount_minor` (`<= 10^14`), non-negative `fee_minor`, and `total_debit == total_credit == amount_minor + fee_minor`, returning the canonical `PostingPhase` (`CREDIT`, `TRANSFER`, `HOLD`, `CAPTURE`, `RELEASE`, `PAYMENT`, `SETTLEMENT`, `REFUND`, `REVERSAL`, `FX_SELL`, `FX_BUY`, `ADJUSTMENT`).
  - PostgreSQL triggers `trg_verify_posting_batch_phase` (`fn_verify_posting_batch_phase`) and `trg_verify_balanced_ledger_tx` (`fn_verify_balanced_ledger_tx`) verify allowed batch phases per `tx_type`, require a `HOLD` batch before withdrawal `CAPTURE`/`RELEASE`, match `principal_minor`/`fee_minor` against the transaction header, and require each `posting_batch_id` entry sum to equal `principal_minor + fee_minor` exactly.
- **No Empty Posted Transactions & Immutable Headers**: `trg_verify_posted_tx_has_entries` forbids committing `SUCCEEDED`, `PARTIALLY_REFUNDED`, `REFUNDED`, or `REVERSED` rows without `>= 1` `POSTED` batch and `>= 2` balanced entries, while `trg_protect_ledger_transaction_header` (`fn_protect_ledger_transaction_header`) locks posted financial header identity fields and enforces legal transaction FSM transitions and monotonic `refunded_amount_minor` updates.

## 2. Normal-Balance Model & Projection Integrity
- `WALLET_AVAILABLE` and `WALLET_HELD` are `LIABILITY` / `CREDIT`-normal (`balance = SUM(CREDIT) - SUM(DEBIT) >= 0`).
- `SYSTEM_EXTERNAL_FUNDING`, `SYSTEM_EXTERNAL_WITHDRAWAL`, `SYSTEM_SETTLEMENT_CLEARING`, and `SYSTEM_FX_LIQUIDITY` (`:S0..:S7`) are `ASSET` / `DEBIT`-normal (`balance = SUM(DEBIT) - SUM(CREDIT)`). Multi-currency FX swaps post linked `FX_SELL` and `FX_BUY` transactions so single-currency zero-sum conservation holds independently per currency.
- Composite FK `fk_wb_account_currency` guarantees `(account_id, currency)` in `wallet_balances` matches `ledger_accounts (id, currency)`, and `trg_verify_wb_ownership` guarantees `wallet_id` matches the backing `ledger_accounts` row.

## 3. Serialization Protocol (`READ COMMITTED` + Deterministic Locks)
Conflicting mutations serialize safely without claiming global `SERIALIZABLE` isolation:
1. Acquire atomic PostgreSQL idempotency slot (`INSERT ... ON CONFLICT DO NOTHING`, `90`-day retention for financial mutations; `24`-hour for standard mutations).
2. Lock `TransactionLimit` row (`FOR UPDATE`) before evaluating daily/monthly spend.
3. Lock participating `wallet_balances` rows in strictly ascending `account_id` order (`FOR UPDATE`) — including globally sorting all participating accounts across both currencies before posting dual-currency FX swaps — with bounded retry on SQLSTATE `40P01` / `40001`.
4. Reject `FROZEN`/`SUSPENDED`/`CLOSED` source or destination wallets (`409`).
5. Validate non-negative customer balance (`409 INSUFFICIENT_FUNDS`), write entries/projections/outbox atomically, and commit.

## 4. Append-Only Immutability, Least-Privilege Roles & Concurrency Partial Indexes
- `ledger_entries`, `ledger_posting_batches`, and `audit_logs` enforce `BEFORE UPDATE OR DELETE` and `BEFORE TRUNCATE` immutability triggers (`fn_immutable_ledger_entries`, `fn_immutable_posting_batches`), `ledger_transactions` blocks deletes (`fn_forbid_delete_transactions`), and least-privilege runtime DB roles (`nexora_migrator`, `nexora_app`, `nexora_readonly` via `REVOKE UPDATE, DELETE, TRUNCATE ... FROM PUBLIC, nexora_app`) restrict application writes to append-only operations.
- Partial unique index `uq_active_hold_per_tx` guarantees at most one active `wallet_holds` lock per withdrawal transaction, while unique batch indexes (`uq_posting_batch_tx_phase`, `uq_posting_batch_withdrawal_terminal`, `uq_posting_batch_single_phase`) prevent duplicate phase posting or withdrawal over-capture.
- Partial unique index `uq_open_dispute_per_tx` enforces at most one `OPEN`/`UNDER_REVIEW` dispute per transaction under concurrency (`409 DISPUTE_ALREADY_OPEN`).
- Partial unique index `uq_open_recon_discrepancy` deduplicates concurrent `OPEN` reconciliation discrepancies.

## 5. Simulator & Scope Disclosure
The built-in `SimulatorProviderAdapter` (`modules/provider_sim`) implements the `PaymentProviderAdapter` protocol (`modules/provider_sim/base.py`) to simulate funding/withdrawal settlement, duplicates, timeouts, and `UNKNOWN` ambiguity deterministically for testing and portfolio evaluation. No live banking rails, card networks, PCI-DSS compliance, or real-money settlement are claimed.
