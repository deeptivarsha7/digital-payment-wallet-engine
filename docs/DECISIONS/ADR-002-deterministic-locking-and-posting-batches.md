# ADR-002: Deterministic Locking, Posting Batches & Header Immutability

## Status
Accepted

## Context
Generic balanced-sum triggers (`SUM(DEBIT) == SUM(CREDIT)`) allow header/leg drift (`header=1000` vs `legs=500`) and multi-phase overposting (`WITHDRAWAL` appending spurious balanced pairs after `HOLD`/`CAPTURE`), while row updates on `ledger_transactions` could alter historical amounts/wallets silently.

## Decision
1. Enforce ascending `account_id` row locks (`SELECT ... FOR UPDATE`) after `TransactionLimit FOR UPDATE` serialization.
2. Bind every `ledger_entries` group to an immutable `ledger_posting_batches` row carrying an explicit `posting_phase` (`HOLD`, `CAPTURE`, `RELEASE`, `CREDIT`, `TRANSFER`, `PAYMENT`, `SETTLEMENT`, `REFUND`, `REVERSAL`), backed by partial unique indexes preventing duplicate phases or mixed `CAPTURE`+`RELEASE`.
3. Enforce trigger-based immutability on `ledger_transactions` identity fields (`amount_minor`, `currency`, `tx_type`, `source_wallet_id`, `destination_wallet_id`, `fee_minor`) and PostgreSQL FSM status checks, alongside `nexora_app` runtime role privilege revocation (`REVOKE UPDATE, DELETE, TRUNCATE`).
