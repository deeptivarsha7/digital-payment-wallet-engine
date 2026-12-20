# NexaPay (Nexora Engine) — System Architecture

NexaPay's backend engine (`nexora`) is a production-grade **modular monolith** written in **Python 3.12 (FastAPI + SQLAlchemy 2.0 Async + AsyncPG)** backed by **PostgreSQL 18**, **Redis**, **Apache Kafka**, **React 19 + TypeScript**, **Prometheus**, and **Grafana**.

## Why Modular Monolith First?
Financial wallet operations (transfers, holds, refunds, settlements) require strict multi-account ACID atomicity. Splitting transfers across microservices prematurely creates distributed two-phase commit hazards and partial failure windows. Nexora enforces all financial invariants inside a single PostgreSQL transaction while isolating domain boundaries (`auth`, `wallet`, `ledger`, `transfer`, `funding`, `withdrawal`, `merchant`, `refund`, `dispute`, `risk`, `reconciliation`, `outbox`, `audit`, `admin`) so any non-core subsystem can be extracted cleanly later.

## Six Architectural Layers
```mermaid
flowchart TD
    UI[React 19 + TypeScript Web Console] --> API[FastAPI REST + WebSocket API & Security Middleware]
    API --> APP[Domain Services: Transfer, Funding, Withdrawal, Merchant, Refund]
    APP --> RISK[Deterministic Rule-Based Risk & Limits Engine]
    APP --> IDEM[PostgreSQL Atomic Idempotency Guard]
    APP --> CORE[Double-Entry Ledger Engine + Sorted Row Locks]
    CORE --> PG[(PostgreSQL 18 + Deferred & Immutability Triggers)]
    CORE --> OUTBOX[Transactional Outbox Table]
    OUTBOX --> WORKER[Outbox Publisher Worker -> Apache Kafka / Event Bus]
    WORKER --> CONSUMERS[Idempotent Consumers: Notifications, WebSocket Push]
    CORE --> RECON[Reconciliation Engine: Provider Match + Ledger-vs-Projection Audit]
    API --> OBS[Prometheus /metrics + Structured JSON Logs + Grafana]
```

---

## Atomic P2P Transfer Sequence Diagram
```mermaid
sequenceDiagram
    autonumber
    actor C as Customer (JWT + Idempotency-Key)
    participant API as FastAPI + Risk Engine
    participant PG as PostgreSQL 18 (READ COMMITTED)
    participant TRG as Deferred DB Triggers
    participant OB as Outbox Worker

    C->>API: POST /api/v1/transfers (recipient, amount_minor, Idempotency-Key)
    API->>PG: BEGIN TX + INSERT INTO idempotency_records ON CONFLICT DO NOTHING
    alt Duplicate Key Already Completed
        PG-->>API: Existing row (lock FOR UPDATE) & compare SHA-256 request_hash
        API-->>C: Return stored 201 replay (or 422 on payload mismatch)
    else Newly Claimed Key (IN_PROGRESS)
        API->>API: Validate recipient, wallets & Risk Engine (428 if step-up needed)
        API->>PG: SELECT ... FROM wallet_balances WHERE account_id IN (...) ORDER BY account_id ASC FOR UPDATE
        PG-->>API: Locked WALLET_AVAILABLE projections
        API->>API: Check balance_minor >= amount_minor (409 Insufficient Funds if not)
        API->>PG: INSERT ledger_transactions + 2 balanced ledger_entries + UPDATE wallet_balances + INSERT outbox_events
        API->>PG: UPDATE idempotency_records SET status='COMPLETED', response_body=...
        API->>TRG: COMMIT TX (runs deferred balanced-entry, currency & posted-tx triggers)
        TRG-->>API: Commit succeeds atomically
        API-->>C: 201 Created (transaction_id, reference)
        OB->>PG: Poll SKIP LOCKED & push TRANSFER_COMPLETED idempotently
    end
```

---

## Core Financial & Concurrency Invariants
1. **Zero-Sum Double-Entry Accounting & Normal-Balance Model**: Every `ledger_transaction` posts >= 2 `ledger_entries` where $\sum \text{DEBIT} = \sum \text{CREDIT}$ per currency. Customer wallets (`LIABILITY`, `CREDIT`-normal) accumulate via `CREDIT - DEBIT`, whereas external settlement clearing accounts (`ASSET`, `DEBIT`-normal, deterministically sharded `:S0..:S7`) accumulate via `DEBIT - CREDIT`.
2. **PostgreSQL Commit-Time Constraint Enforcement**:
   - `trg_verify_balanced_ledger_tx` (`DEFERRABLE INITIALLY DEFERRED` on `ledger_entries`): verifies `>= 2` entries, matching entry/account/transaction currency, and `SUM(DEBIT) == SUM(CREDIT)`.
   - `trg_verify_posted_tx_has_entries` (`DEFERRABLE INITIALLY DEFERRED` on `ledger_transactions`): rejects any `SUCCEEDED`/`PARTIALLY_REFUNDED`/`REFUNDED`/`REVERSED` transaction committed with missing entries.
   - `trg_immutable_ledger_entries` & `trg_immutable_audit_logs` (`BEFORE UPDATE OR DELETE`): make financial history strictly append-only.
3. **Isolation Level (`READ COMMITTED` + Deterministic Row Locking)**: Uses PostgreSQL's `READ COMMITTED` paired with explicit sorted `SELECT ... FOR UPDATE` locks (`ORDER BY account_id ASC`) across participating accounts and bounded retry handling on SQLSTATE `40P01` / `40001` (`run_with_deadlock_retry`), avoiding unnecessary serialization aborts while guaranteeing strict serializability on account balance mutations.
4. **Atomic Idempotency Reservation**: `acquire_idempotency` inserts `IN_PROGRESS` via `ON CONFLICT DO NOTHING` **before** running domain logic inside the transaction, locks existing rows on conflict to inspect `request_hash` (`422` on mismatch) or replay cached results, and exposes periodic cleanup (`purge_expired_idempotency_records`) for expired rows.
5. **Reversal & Spent-Money Policy (`HTTP 409`)**: Full and multiple partial refunds (`POST /api/v1/refunds` and `POST /api/v1/admin/transactions/{id}/reverse`) issue immutable compensating entries against the original transaction under row-level transaction lock (`FOR UPDATE`), capping cumulative refunds at `amount_minor`. If the recipient has already spent the funds (`balance_minor < refund_amount` under `allow_negative=false`), the reversal rejects deterministically with **HTTP 409 (`INSUFFICIENT_FUNDS`)** and records the rejected attempt in `audit_logs`.
6. **Provider Webhook Integrity & Full Reconciliation**: Webhooks require fresh `X-Nexora-Timestamp`, valid constant-time `HMAC-SHA256(timestamp + "." + raw_body)`, unique `provider_event_id`, valid FSM transition, and matching `amount_minor` + `currency` (`409 REJECTED_AMOUNT_MISMATCH` if tampered). Reconciliation verifies external provider records **and** internal per-currency zero-sum invariants, ledger-vs-projection consistency across all accounts, and zero negative user wallet balances.
