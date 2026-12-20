# NexaPay — Digital Wallet & Double-Entry Ledger Engine

**One Tap. Infinite Possibilities.** *A smarter payment experience.*

NexaPay is an ACID-compliant digital wallet platform and append-only double-entry accounting engine built with **Python 3.12, FastAPI, SQLAlchemy 2.0 (`asyncio` + `asyncpg`), PostgreSQL 16/18, Redis, Kafka, React 18, TypeScript, and Vite**. Every balance movement is recorded as balanced, immutable debit/credit ledger entries in 64-bit integer minor units with deterministic PostgreSQL row-level locking, database-level idempotency reservation, HMAC-signed provider webhooks, transactional outbox publishing, automated ledger-to-projection reconciliation, and full-stack observability.

---

## Key Engineering Highlights

| Pillar | What NexaPay Implements |
| --- | --- |
| **Double-Entry Accounting Model** | Explicit `accounting_category` (`ASSET`, `LIABILITY`, `REVENUE`, `EQUITY`) and `normal_balance` (`DEBIT` vs `CREDIT`) per `ledger_accounts` row (`WalletBalance` maintained transactionally inside the same DB commit). |
| **Database-Enforced Immutability** | PostgreSQL `BEFORE UPDATE OR DELETE` trigger blocking ledger entry edits, `DEFERRABLE INITIALLY DEFERRED` commit-time zero-sum balance & currency trigger (`trg_verify_balanced_ledger_tx`), and empty posted-transaction guard (`trg_verify_posted_tx_has_entries`). |
| **Concurrency & Deadlock Prevention** | Deterministic ascending `UUID` lock ordering (`SELECT ... ORDER BY id ASC FOR UPDATE`) + sharded external clearing accounts (`8` shards) to prevent two-way deadlocks and hot-wallet contention. |
| **Race-Safe Idempotency** | Canonical SHA-256 request hashing + atomic `INSERT ... ON CONFLICT DO NOTHING` reservation before financial writes (`422` on payload mismatch, exact cached replay on retries, scheduled/CLI expiry cleanup). |
| **Payment Lifecycle & Risk** | P2P transfers, deposits via `payment_intents` & HMAC-SHA256 `timestamp.raw_body` webhooks (5-min replay guard), held withdrawals with rollback release, merchant QR checkouts, full & partial refunds, admin reversals (`409` on spent funds), TOTP step-up authentication (`428`), disputes, and recurring schedules with PostgreSQL `SAVEPOINT` isolation. |
| **Security & RBAC** | Argon2id password hashing, 15-min JWT access tokens, rotating SHA-256 refresh tokens with reuse-detection family revocation, Redis + in-memory rate limiting, velocity tracking, and `CUSTOMER` / `SUPPORT` / `ADMIN` RBAC guards. |
| **Observability & DevOps** | Structured JSON logs with correlation `X-Request-ID`, Prometheus `/metrics`, Grafana dashboard provisioning, Docker Compose multi-service stack, standalone `python -m nexora.workers.reconciler` CronJob worker, and GitHub Actions CI. |

---

## Architecture Overview

```text
  React 18 + Vite UI  ──▶  FastAPI REST & WebSocket API  ──▶  Ledger & Risk Core Services
  (/api/v1 & /ws)          • Request-ID + Security Headers    • Ascending UUID Lock Ordering
                           • Hybrid Redis Rate Limiter        • INSERT ON CONFLICT Idempotency
                           • RBAC & Step-Up (TOTP) Guards     • Normal-Balance Posting Engine
                                    │                                    │
                        HMAC Webhook│                                    ▼
                        Verification│                     PostgreSQL 16/18 (Primary SoR)
                                    │                     • ledger_transactions & ledger_entries
                                    ▼                     • COMMIT Triggers (Balanced & Immutable)
                       Mock Settlement Provider           • wallet_balances, payment_intents, outbox
                                                                         │
                                                                         ▼
                                                       Reconciler Worker & Outbox Dispatcher
                                                       • Recomputes ledger vs WalletBalance
                                                       • Matches provider records & flags drift
```

See deep-dive technical docs:
- [System Architecture & Atomic Transfer Sequence](docs/architecture/ARCHITECTURE.md)
- [Relational ER Diagram & Accounting Model](docs/database/SCHEMA.md)
- [End-to-End Payment Workflows](docs/workflows/PAYMENT_WORKFLOWS.md)
- [REST API & WebSocket Specification](docs/api/API_SPEC.md)
- [Security & Threat Model](docs/security/SECURITY.md)
- [Verification & Benchmark Report](docs/test-reports/VERIFICATION_REPORT.md)

---

## Repository Structure

```text
payment_system/
├── backend/
│   ├── alembic/                     # Async Alembic env + 0001/0002 schema & PG trigger migrations
│   ├── src/nexora/
│   │   ├── core/                    # Config validator, DB engine, triggers, money, security, metrics
│   │   ├── modules/                 # auth, wallet, ledger, transfer, funding, withdrawal, merchant,
│   │   │                            # refund, dispute, recurring, risk, reconciliation, outbox, admin
│   │   └── workers/reconciler.py    # Standalone reconciliation + idempotency cleanup CLI worker
│   └── tests/                       # 20 unit, security, DB-invariant, concurrency & E2E tests + load_test.py
├── frontend/                        # React 18, TypeScript, Vite UI + Nginx reverse proxy config
├── infrastructure/                  # Postgres init SQL, Prometheus scrape config, Grafana dashboard, k6
├── docs/                            # Mermaid ER & Sequence diagrams, API specs, workflows, verification report
├── scripts/run_local_stack.py       # One-command local PostgreSQL 18 + Alembic + Seed + API launcher
└── docker-compose.yml               # Full Postgres, Redis, Kafka, Backend, Reconciler, Frontend, Prometheus, Grafana
```

---

## Quick Start

### Option A: One-Command Local Python + Vite Setup (No Docker Required)

Requires Python 3.12+, Node 20+, and local PostgreSQL binaries:

```powershell
# 1. Start isolated PostgreSQL, run Alembic migrations, seed ledger data, and launch FastAPI on :8000
.\backend\.venv\Scripts\python.exe .\scripts\run_local_stack.py

# 2. In a second terminal, launch the React frontend on :5173
cd frontend
npm install
npm run dev
```

Open:
- **NexaPay Web App**: `http://localhost:5173`
- **Swagger / OpenAPI Docs**: `http://localhost:8000/docs`
- **Health & Readiness Probes**: `http://localhost:8000/health/live`, `http://localhost:8000/health/ready`
- **Prometheus Metrics**: `http://localhost:8000/metrics`

### Option B: Full Containerized Stack (Docker Compose)

```bash
docker compose up --build
# Optional standalone reconciliation CronJob worker:
docker compose --profile worker run --rm reconciler python -m nexora.workers.reconciler --once --strict
```

Endpoints in Compose: Frontend (`http://localhost:5173`), API (`http://localhost:8000/docs`), Prometheus (`http://localhost:9090`), Grafana (`http://localhost:3000`).

---

## Seeded Local Development Accounts (`python -m nexora.seed`)

For local testing after running `nexora.seed` (never exposed in customer-facing production UI):

| Role | Email | Password |
| --- | --- | --- |
| Super Admin | `admin@nexora.dev` | `Admin@123456` |
| Customer (User A) | `aarav@nexora.dev` | `Demo@123456` |
| Customer (User B) | `diya@nexora.dev` | `Demo@123456` |
| Merchant | `merchant@nexora.dev` | `Demo@123456` |

---

## Verification & Benchmark Results

All checks executed against real **PostgreSQL 18.4**:

- **Ruff Lint**: `ruff check src tests alembic` -> **All checks passed**
- **Alembic Lifecycle**: `alembic upgrade head && alembic downgrade base && alembic upgrade head` -> **Passed**
- **Backend Automated Test Suite (`pytest -v --tb=short`)**: **20 / 20 passed in 24.99s**
  - `100` concurrent `₹100` withdrawals against `₹1,000` balance -> **10 succeeded (`201`), 90 rejected (`409 INSUFFICIENT_FUNDS`)**, final balance `₹0.00`
  - `10 A -> B` + `10 B -> A` simultaneous transfers -> **20/20 succeeded, 0 deadlocks**
  - `10` simultaneous retries with same `Idempotency-Key` -> **1 execution + 9 replays**, mutated payload rejected (`422`)
  - PostgreSQL `DEFERRABLE` commit trigger blocks unbalanced entries and `BEFORE UPDATE OR DELETE` blocks ledger modification
- **Reconciliation Strict Smoke Check (`python -m nexora.workers.reconciler --once --strict`)**: **Passed (`exit 0`)**, `16` accounts audited, `0` unbalanced transactions, `0` projection drift
- **Frontend Build (`tsc -b && vite build`)**: **Succeeded in 4.88s** (`✓ 1604 modules transformed`)
