# ADR-004: PostgreSQL as Authoritative System of Record vs Redis Ephemeral Coordination

## Status
Accepted

## Context
Caching layers or token/velocity stores can create split-brain accounting if used as financial truth. Network failures, restarts, or cache evictions must never erase ledger history, idempotency locks, or committed spending-limit consumption.

## Decision
- **PostgreSQL 18** is the sole authoritative financial system of record for `wallets`, `ledger_accounts`, `wallet_balances`, `ledger_transactions`, `ledger_posting_batches`, `ledger_entries`, `transaction_limits`, `idempotency_records`, `outbox_events`, `scheduled_jobs`, and `audit_logs`.
- **Redis** is restricted strictly to ephemeral, non-authoritative coordination: HTTP rate limiting, short-lived WebSocket single-use tickets, and cross-worker WebSocket Pub/Sub fan-out (`ws_hub`).
- Outgoing spending limits and burst velocity checks (`risk/service.py`) execute inside the same PostgreSQL ACID transaction under serialized row locks (`User FOR NO KEY UPDATE -> TransactionLimit FOR UPDATE`), never trusting un-transactional Redis increments as the authority for monetary limits.

## Consequences
- Redis restarts or evictions cannot cause financial double-spends, lost idempotency keys, or bypassed daily/monthly KYC spending caps.
- Outside development/test (`APP_ENV != development`), startup validation in `Settings` requires `REDIS_ENABLED=true` so distributed rate limits fail closed rather than falling back silently to per-process memory.
