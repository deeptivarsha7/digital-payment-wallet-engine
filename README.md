# NexaPay — Digital Wallet & Double-Entry Ledger Engine

**One Tap. Infinite Possibilities.** *A smarter payment experience.*

NexaPay is an ACID-compliant digital wallet platform and append-only double-entry accounting engine built with **Python 3.12, FastAPI, SQLAlchemy 2.0 (`asyncio` + `asyncpg`), PostgreSQL 18, Redis, Kafka, React 19, TypeScript, and Vite**. Every balance movement is recorded as balanced, immutable debit/credit ledger entries in 64-bit integer minor units with deterministic PostgreSQL row-level locking, serialized spending-limit enforcement, durable database idempotency reservation, HMAC-signed provider webhooks, claim/lease transactional outbox publishing, keyset-paginated reconciliation, and full-stack observability.

---

## Key Engineering Highlights

| Pillar | What NexaPay Implements |
| --- | --- |
| **Double-Entry Accounting Model** | Explicit `accounting_category` (`ASSET`, `LIABILITY`, `REVENUE`, `EQUITY`) and `normal_balance` (`DEBIT` vs `CREDIT`) per `ledger_accounts` row (`WalletBalance` maintained atomically inside the same DB transaction). |
| **Database-Enforced Immutability & Bounds** | PostgreSQL `BEFORE UPDATE OR DELETE` & `BEFORE TRUNCATE` triggers on `ledger_entries` & `audit_logs`, `DEFERRABLE INITIALLY DEFERRED` commit-time zero-sum balance & currency triggers, upper-bound/currency `CHECK` constraints, and least-privilege `PUBLIC` DDL revocations. |
| **Serialized Limits & Concurrency** | Deterministic ascending `UUID` lock ordering on `wallet_balances` + row-locked `transaction_limits` (`SELECT ... FOR UPDATE`) serializing concurrent limit consumption + `8`-shard clearing accounts preventing hot-wallet contention. |
| **Durable Idempotency** | Canonical SHA-256 request hashing + atomic `INSERT ... ON CONFLICT DO NOTHING` reservation (`90`-day retention for financial operations, `24`-hour for standard operations, never purging `IN_PROGRESS`). |
| **Security, Cookies & WebSockets** | Argon2id password hashing, in-memory 15-min JWT access tokens (zero `localStorage` tokens), `HttpOnly`/`SameSite=Lax` refresh cookies + CSRF double-submit protection, `FOR UPDATE`-locked rotation with reuse family revocation, session-bound step-up tokens, and single-use opaque WebSocket tickets. |
| **Outbox Claim/Lease & Reconciliation** | `FOR UPDATE SKIP LOCKED` lease-based outbox publishing (delivering to Kafka outside DB transactions + recovering expired worker leases), webhook delivery attempt tracking & secret rotation, keyset-paginated windowed reconciliation, and stuck `UNKNOWN` settlement recovery. |
| **Observability & DevOps** | Fail-closed production config validation, structured JSON logs with `X-Request-ID`, Prometheus `/metrics`, Grafana dashboard, Docker Compose (`postgres:18-alpine`), `python -m nexora.workers.reconciler`, and GitHub Actions CI (`ruff`, `mypy`, Alembic lifecycle, `pytest` + Hypothesis). |

---

## Architecture Overview

```text
  React 19 + Vite UI  ──▶  FastAPI REST & WebSocket API  ──▶  Ledger & Risk Core Services
  (/api/v1 & /ws)          • HttpOnly Refresh + CSRF Guard    • Serialized Limit Locks (FOR UPDATE)
                           • Single-Use WS Ticket Auth        • Ascending UUID Account Locks
                           • RBAC & Session-Bound Step-Up     • INSERT ON CONFLICT Idempotency
                                    │                                    │
                        HMAC Webhook│                                    ▼
                        Verification│                     PostgreSQL 18 (Authoritative SoR)
                                    │                     • ledger_transactions & ledger_entries
                                    ▼                     • COMMIT + NO-TRUNCATE Triggers
                       Mock Settlement Provider           • wallet_balances, payment_intents, outbox
                                                                         │
                                                                         ▼
                                                       Reconciler Worker & Outbox Dispatcher
                                                       • Recomputes ledger vs WalletBalance
                                                       • Matches provider records & flags drift
```

See deep-dive technical docs:
- [System Architecture & Atomic Transfer Sequence](docs/architecture/ARCHITECTURE.md)
- [Financial Accounting Invariants](docs/FINANCIAL_INVARIANTS.md)
- [Threat Model & Mitigation Matrix](docs/THREAT_MODEL.md)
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
│   ├── alembic/                     # Async Alembic env + 0001..0004 migrations & PG triggers
│   ├── src/nexora/
│   │   ├── core/                    # Config validator, DB engine, triggers, money, security, metrics
│   │   ├── modules/                 # auth, wallet, ledger, transfer, funding, withdrawal, merchant,
│   │   │                            # refund, dispute, recurring, risk, reconciliation, outbox, admin
│   │   └── workers/reconciler.py    # Standalone reconciliation, UNKNOWN recovery & maintenance CLI
│   └── tests/                       # Unit, Hypothesis, security, DB-invariant, concurrency & E2E tests
├── frontend/                        # React 19, TypeScript, Vite UI + Nginx reverse proxy config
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
- **Mypy Type Check**: `mypy src` -> **Success: no issues found in 90 source files**
- **Alembic Lifecycle**: `alembic upgrade head && alembic downgrade base && alembic upgrade head` (`0001` -> `0002` -> `0003` -> `0004`) -> **Passed**
- **Backend Automated Test Suite (`pytest -v --tb=short`)**: **32 / 32 passed in 131.36s** (`0` warnings, `0` failures)
  - `100` concurrent `₹100` withdrawals against `₹1,000` balance -> **10 succeeded (`201`), 90 rejected (`409`)**, final balance `₹0.00`
  - Daily spending limit boundary race (`5` simultaneous requests at limit) -> **1 succeeded (`201`), 4 blocked (`403`)**
  - Concurrent partial refunds (`3` simultaneous refunds on `₹100`) -> **2 succeeded (`201`), 1 rejected (`422`)**
  - `10 A -> B` + `10 B -> A` simultaneous transfers -> **20/20 succeeded, 0 deadlocks**
  - `5`-way concurrent refresh rotation -> **1 succeeded (`200`), 4 blocked (`401`)**, cross-session step-up & MFA password bypass blocked (`401`), encrypted TOTP (`enc:v1:...`), and isolated rejected risk audit persistence verified
  - Hypothesis property-based minor-unit & zero-sum conservation tests, PostgreSQL `PostingTemplate` + header/leg reconciliation & `wallet_balances` ownership triggers, and clean empty-DB Alembic migration parity test
- **Reconciliation & `UNKNOWN` Recovery CLI (`python -m nexora.workers.reconciler --once --strict`)**: **Passed (`exit 0`)**, `16` accounts audited, `0` unbalanced transactions, `0` projection drift
- **Frontend Suite & Build (`npm test && tsc -b && vite build`)**: **7 / 7 Vitest passed** + **Built in 16.37s** (`✓ 1606 modules transformed`)
