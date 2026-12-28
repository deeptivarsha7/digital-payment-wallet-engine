# NexaPay (Nexora Engine) — System Architecture

NexaPay is a digital wallet application powered by **Nexora**, an engineered **modular monolith** double-entry ledger core written in **Python 3.12 (FastAPI + SQLAlchemy 2.0 Async + AsyncPG)** backed by **PostgreSQL 18**, **Redis**, **Apache Kafka**, **React 19 + TypeScript**, **Prometheus**, and **Grafana**, operating with a simulated external payment provider (`SimulatorProviderAdapter`).

## Why Modular Monolith First?
Financial wallet operations (transfers, holds, dual-currency FX swaps, refunds, settlements) require strict multi-account ACID atomicity. Splitting transfers across microservices prematurely creates distributed two-phase commit hazards and partial failure windows. Nexora enforces all financial invariants inside a single PostgreSQL transaction while isolating domain boundaries (`auth`, `contacts`, `wallet`, `fx`, `ledger`, `transfer`, `funding`, `withdrawal`, `merchant`, `refund`, `dispute`, `risk`, `reconciliation`, `outbox`, `audit`, `admin`) so any non-core subsystem can be extracted cleanly later.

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
    participant OB as Claim/Lease Outbox Worker

    C->>API: POST /api/v1/transfers (recipient, amount_minor, Idempotency-Key)
    API->>PG: BEGIN TX + INSERT INTO idempotency_records ON CONFLICT DO NOTHING
    alt Duplicate Key Already Completed
        PG-->>API: Existing row (lock FOR UPDATE) & compare SHA-256 request_hash
        API-->>C: Return stored 201 replay (or 422 on payload mismatch)
    else Newly Claimed Key (IN_PROGRESS)
        API->>PG: SELECT ... FROM transaction_limits WHERE wallet_id=:src FOR UPDATE + check limits
        API->>PG: SELECT ... FROM wallet_balances WHERE account_id IN (...) ORDER BY account_id ASC FOR UPDATE
        PG-->>API: Locked WALLET_AVAILABLE projections
        API->>API: Check balance_minor >= amount_minor (409 Insufficient Funds if not)
        API->>PG: INSERT ledger_transactions + 2 balanced ledger_entries + UPDATE wallet_balances + INSERT outbox_events
        API->>PG: UPDATE idempotency_records SET status='COMPLETED', response_body=...
        API->>TRG: COMMIT TX (runs deferred balanced-entry, currency & posted-tx triggers)
        TRG-->>API: Commit succeeds atomically
        API-->>C: 201 Created (transaction_id, reference)
        OB->>PG: Tx1: Claim SKIP LOCKED + lease (commit, releasing DB locks before Kafka I/O)
        OB->>PG: Tx2: Mark PUBLISHED/RETRYING & push notifications idempotently
    end
```

---

## Core Financial & Concurrency Invariants
1. **Zero-Sum Double-Entry Accounting & Normal-Balance Model**: Every `ledger_transaction` posts >= 2 `ledger_entries` where $\sum \text{DEBIT} = \sum \text{CREDIT}$ per currency. Customer wallets (`LIABILITY`, `CREDIT`-normal) accumulate via `CREDIT - DEBIT`, whereas external settlement clearing accounts (`ASSET`, `DEBIT`-normal, deterministically sharded `:S0..:S7`) accumulate via `DEBIT - CREDIT`.
2. **PostgreSQL Commit-Time Constraint Enforcement & Trusted Projection Writes**:
   - `trg_verify_balanced_ledger_tx` (`DEFERRABLE INITIALLY DEFERRED` on `ledger_entries`): verifies `>= 2` entries, matching entry/account/transaction currency, and `SUM(DEBIT) == SUM(CREDIT)`.
   - `trg_verify_posted_tx_has_entries` (`DEFERRABLE INITIALLY DEFERRED` on `ledger_transactions`): rejects any `SUCCEEDED`/`PARTIALLY_REFUNDED`/`REFUNDED`/`REVERSED` transaction committed with missing entries.
   - `trg_immutable_ledger_entries`, `trg_immutable_audit_logs` (`BEFORE UPDATE OR DELETE`) & `trg_no_truncate_*` (`BEFORE TRUNCATE`): make financial history strictly append-only alongside `REVOKE UPDATE, DELETE, TRUNCATE ... FROM PUBLIC` and `10^14` upper-bound `CHECK` constraints.
   - `wallet_balances` Write Restriction (`0009_projection_write_guard`): `nexora_app` holds `SELECT`-only table access on `wallet_balances` and writes solely through `SECURITY DEFINER` helpers (`fn_init_wallet_balance_projection` and `fn_apply_wallet_balance_projection`), guarded by `trg_protect_wallet_balances_projection` and commit-time `trg_verify_wb_matches_ledger` asserting exact parity with immutable `ledger_entries`.
3. **Isolation Level (`READ COMMITTED` + Serialized Limit & Account Locks)**: Uses PostgreSQL's `READ COMMITTED` paired with deterministic row locking (`User FOR NO KEY UPDATE -> TransactionLimit FOR UPDATE` before spend aggregation -> ascending `WalletBalance` locks by `account_id ASC`) and bounded retry handling on SQLSTATE `40P01` / `40001`. Rather than claiming global serializability for the whole database, every financial writer follows this identical locking protocol to serialize conflicting account, spending-limit, and burst-velocity mutations cleanly without `AB -> BA` deadlocks.
4. **Client Web-Shell Scope**: React 19 UI provides an installable web-shell `manifest.webmanifest` without offline caching or offline queueing of financial mutations; retries operate against durable server-side idempotency keys (`sessionStorage`-persisted across reloads).
5. **Durable Atomic Idempotency Reservation**: `acquire_idempotency` inserts `IN_PROGRESS` via `ON CONFLICT DO NOTHING` **before** running domain logic, defaults `FINANCIAL` operation keys to `90`-day retention (`STANDARD` keys `24`h), never expires `IN_PROGRESS` keys, and replays stored responses on duplicate retries (`422` on payload mismatch).
6. **Reversal & Spent-Money Policy (`HTTP 409`)**: Full and multiple partial refunds (`POST /api/v1/refunds` and `POST /api/v1/admin/transactions/{id}/reverse`) lock the original `LedgerTransaction` `FOR UPDATE` and issue immutable compensating entries against the original transaction, capping cumulative refunds at `amount_minor`. If the recipient has already spent the funds (`balance_minor < refund_amount` under `allow_negative=false`), the reversal rejects deterministically with **HTTP 409 (`INSUFFICIENT_FUNDS`)** and records the rejected attempt in `audit_logs`.
7. **Outbox Claim/Lease, Post-Commit Notifications & Scalable Reconciliation**: The outbox publisher claims batches via `SKIP LOCKED` + lease expiration (with adaptive mid-batch lease renewal), commits immediately before Kafka network I/O, finalizes `PUBLISHED`/`RETRYING` in a second short transaction, dispatches WebSocket alerts strictly post-commit (relayed across workers via Redis Pub/Sub), and runs Kafka consumption under a supervised backoff loop. Reconciliation scans provider and ledger records via keyset-paginated batches and SQL `NOT EXISTS` anti-joins (`window_hours` / `batch_size`), updates `reconciliation_checkpoints`, separates external settlement matching from internal zero-sum/projection audits, deduplicates `OPEN` discrepancies via partial unique index `uq_open_recon_discrepancy`, and safely resolves stuck `UNKNOWN` states only against verified terminal provider records (`operation_type`, `internal_transaction_id`, `amount_minor`, `currency`) behind `PaymentProviderAdapter`.

---

## C4 Architecture Views (Context & Container Diagrams)

### C4 Level 1 — System Context
```mermaid
flowchart LR
    Cust["Customer / Merchant User"] -->|HTTPS SPA & WebSocket| NexaPay["NexaPay Wallet Platform (Nexora Engine)"]
    Ops["Finance / Risk / Support Staff"] -->|HTTPS Step-Up Admin UI| NexaPay
    NexaPay -->|"Signed HMAC Webhooks (SimulatorAdapter)"| ExtRail["Simulated Payment Provider"]
    NexaPay -->|"Prometheus /metrics & JSON Logs"| Obs["Prometheus & Grafana Stack"]
```

### C4 Level 2 — Container Diagram
```mermaid
flowchart TB
    Browser["React 19 + TypeScript SPA (Nginx)"] -->|"HTTPS /api/v1 + WS /ws/notifications"| API["FastAPI Modular Monolith (uvicorn)"]
    API -->|"asyncpg Least-Privilege Runtime Role"| PG["PostgreSQL 18 (Authoritative Financial SoR)"]
    API -->|"Rate Limits, Velocity, WS Tickets & PubSub"| Redis["Redis 7"]
    OutboxW["Outbox & Scheduled Jobs Workers"] -->|"SKIP LOCKED Lease Poll"| PG
    OutboxW -->|"Publish Domain Events"| Kafka["Apache Kafka"]
    NotifW["Notification Consumer Worker"] -->|Consume Events & Push Alerts| Kafka
    NotifW --> PG
    ReconW["Reconciler & Maintenance Worker"] -->|"REPEATABLE READ Parity + Checkpoints"| PG
    RecurringW["Recurring Payments Worker"] -->|"SAVEPOINT Cycles"| PG
```

