# NexaPay (Nexora Engine) — Database Schema & Accounting Model

All schema migrations live in `backend/alembic/versions/` (`0001_initial_nexora_schema.py` through `0009_projection_write_guard.py`) using explicit self-contained DDL and PostgreSQL invariant triggers (`backend/src/nexora/core/db_triggers.py`). See [Financial Accounting Invariants](file:///d:/DEEPTI/Projects/payment_system/docs/FINANCIAL_INVARIANTS.md).

---

## 1. Accounting Normal-Balance Model

Every `ledger_accounts` row carries an explicit `accounting_category` and `normal_balance` so balance projections and ledger audits follow strict double-entry accounting rules rather than applying `credits - debits` blindly across assets and liabilities:

| Account Type | Accounting Category | Normal Balance | Increase Entry | Decrease Entry | Projection Formula | Allow Negative |
| --- | --- | --- | --- | --- | --- | --- |
| `WALLET_AVAILABLE` | `LIABILITY` | `CREDIT` | `CREDIT` | `DEBIT` | `SUM(CREDIT) - SUM(DEBIT)` | `false` (`CHECK >= 0`) |
| `WALLET_HELD` | `LIABILITY` | `CREDIT` | `CREDIT` | `DEBIT` | `SUM(CREDIT) - SUM(DEBIT)` | `false` (`CHECK >= 0`) |
| `SYSTEM_FEE_REVENUE` | `REVENUE` | `CREDIT` | `CREDIT` | `DEBIT` | `SUM(CREDIT) - SUM(DEBIT)` | `true` |
| `SYSTEM_EXTERNAL_FUNDING:S0..S7` | `ASSET` | `DEBIT` | `DEBIT` | `CREDIT` | `SUM(DEBIT) - SUM(CREDIT)` | `true` |
| `SYSTEM_EXTERNAL_WITHDRAWAL:S0..S7` | `ASSET` | `DEBIT` | `DEBIT` | `CREDIT` | `SUM(DEBIT) - SUM(CREDIT)` | `true` |
| `SYSTEM_SETTLEMENT_CLEARING:S0..S7` | `ASSET` | `DEBIT` | `DEBIT` | `CREDIT` | `SUM(DEBIT) - SUM(CREDIT)` | `true` |
| `SYSTEM_FX_LIQUIDITY:S0..S7` | `ASSET` | `DEBIT` | `DEBIT` | `CREDIT` | `SUM(DEBIT) - SUM(CREDIT)` | `true` |
| `SYSTEM_ADJUSTMENT` | `EQUITY` | `CREDIT` | `CREDIT` | `DEBIT` | `SUM(CREDIT) - SUM(DEBIT)` | `true` |

> **Why Shard System Clearing Accounts (`S0..S7`)?**
> Locking a single global funding/withdrawal clearing account row would serialize concurrent deposits across unrelated users onto one hotspot lock. Deterministically sharding clearing accounts across 8 buckets (`crc32(wallet_id) % 8`) preserves full `WalletBalance` auditability while allowing concurrent deposits across wallets to proceed in parallel.

---

## 2. Entity-Relationship Diagram (Core Financial Domain)

```mermaid
erDiagram
    USERS ||--o{ USER_SESSIONS : owns
    USERS ||--|| USER_CREDENTIALS : has
    USERS ||--o{ WALLETS : owns
    USERS ||--o{ PAYMENT_METHODS : links
    WALLETS ||--|| TRANSACTION_LIMITS : enforces
    WALLETS ||--o{ LEDGER_ACCOUNTS : maps_to
    WALLETS ||--o{ TRANSACTION_HOLDS : reserves
    LEDGER_ACCOUNTS ||--|| WALLET_BALANCES : projects
    LEDGER_TRANSACTIONS ||--o{ LEDGER_ENTRIES : contains
    LEDGER_ACCOUNTS ||--o{ LEDGER_ENTRIES : records
    LEDGER_TRANSACTIONS ||--o{ TRANSACTION_STATE_HISTORY : tracks
    LEDGER_TRANSACTIONS ||--o{ REFUNDS : compensated_by
    LEDGER_TRANSACTIONS ||--o{ DISPUTES : challenged_by
    RECONCILIATION_RUNS ||--o{ RECONCILIATION_DISCREPANCIES : detects

    USERS {
        uuid id PK
        string email UK
        string phone UK
        string role
        string status
    }
    WALLETS {
        uuid id PK
        string wallet_reference UK
        uuid user_id FK
        char currency
        boolean is_default
        string status
    }
    LEDGER_ACCOUNTS {
        uuid id PK
        string account_code UK
        uuid wallet_id FK
        string account_type
        string accounting_category
        string normal_balance
        char currency
        boolean is_system
        boolean allow_negative
    }
    WALLET_BALANCES {
        uuid account_id PK,FK
        uuid wallet_id FK
        char currency
        bigint balance_minor
        bigint version
    }
    LEDGER_TRANSACTIONS {
        uuid id PK
        string reference UK
        string tx_type
        string status
        char currency
        bigint amount_minor
        bigint refunded_amount_minor
        string external_reference UK
    }
    LEDGER_ENTRIES {
        uuid id PK
        uuid transaction_id FK
        uuid account_id FK
        string entry_type
        bigint amount_minor
        char currency
        bigint balance_after_minor
    }
    IDEMPOTENCY_RECORDS {
        uuid id PK
        uuid user_id
        string operation
        string idempotency_key
        char request_hash
        string status
        int response_status_code
        jsonb response_body
        timestamptz expires_at
    }
```

---

## 3. Core Tables Summary (37 Relational Tables)

| Domain | Tables | Key Integrity Guarantees |
| --- | --- | --- |
| **Identity, Contacts & Security** | `users`, `user_credentials`, `user_sessions`, `beneficiaries` | Unique E.164 phone/email, `users.kyc_tier` (`BASIC`/`VERIFIED`/`FULL`), Argon2id hashes, Fernet-encrypted `mfa_secret` (`VARCHAR(256)`), `last_totp_step` anti-replay + HMAC recovery hashes, rotating `refresh_token_hash` with `token_family_id` reuse family revocation, column-restricted `nexora_readonly` hiding secret hashes, `uq_user_beneficiary` + `chk_beneficiary_not_self` |
| **Wallets, FX & Limits** | `wallets`, `transaction_holds`, `transaction_limits`, `spending_budgets`, `fx_quotes`, `fx_conversions` | `UNIQUE(user_id, currency, label)`, status + explicit `frozen_by` (`OWNER`/`ADMIN`/`SYSTEM`) checks, `0 < per_tx <= daily <= monthly` + atomic business-timezone usage counters, partial unique `uq_active_hold_per_tx`, 90s time-bounded `fx_quotes`, immutable `FX_SELL`/`FX_BUY` link in `fx_conversions` |
| **Double-Entry Core** | `ledger_accounts`, `wallet_balances`, `ledger_transactions`, `ledger_posting_batches`, `ledger_entries`, `transaction_state_history` | Account-type/category/normal-balance map `CHECK`, composite `fk_wb_account_currency`, non-negative user `wallet_balances`, `wallet_balances` direct-write lock + deferred `trg_verify_wb_matches_ledger` (`nexora_app` restricted to `SELECT` + `SECURITY DEFINER` projection functions), immutable posted transaction financial headers & DB FSM trigger, `ledger_posting_batches` phase partial unique indexes preventing withdrawal overposting, deferred batch balanced-sum trigger, `BEFORE UPDATE/DELETE/TRUNCATE` immutability triggers (`nexora_app` restricted to `SELECT, INSERT`) |
| **Payments & Commerce** | `idempotency_records`, `payment_methods`, `payment_requests`, `merchants`, `merchant_payment_links`, `merchant_settlements`, `refunds`, `disputes`, `recurring_payments` | `UNIQUE(user_id, operation, idempotency_key)` with `ON CONFLICT DO NOTHING`, `90`-day `FINANCIAL` retention, partial unique `uq_open_dispute_per_tx`, calendar-clamped `recurring_payments` |
| **Provider, Outbox & Governance** | `provider_transactions`, `webhook_events`, `scheduled_jobs`, `outbox_events`, `processed_events`, `notifications`, `risk_assessments`, `reconciliation_runs`, `reconciliation_discrepancies`, `admin_approval_requests`, `audit_logs` | Composite unique `(provider_name, provider_event_id)` webhooks, strict schema + shared recovery evidence validation, durable PostgreSQL `scheduled_jobs`, lease-locked `outbox_events`, `UNIQUE(event_id, consumer_group)`, `uq_open_recon_discrepancy`, dual-control `admin_approval_requests` (`chk_admin_approval_distinct_checker`), append-only `audit_logs` trigger |
