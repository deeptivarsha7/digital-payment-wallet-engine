# NexaPay (Nexora Engine) — Digital Wallet & Double-Entry Ledger Engine

**One Tap. Infinite Possibilities.** *A smarter payment experience.*

NexaPay (powered by the **Nexora** modular-monolith Python engine in `backend/src/nexora`) is a production-inspired digital wallet platform and append-only double-entry accounting system built with **Python 3.12, FastAPI, SQLAlchemy 2.0 (`asyncio` + `asyncpg`), PostgreSQL 18, Redis, Kafka, React 19, TypeScript, and Vite**. Every balance movement is recorded as balanced, immutable debit/credit ledger entries grouped into `ledger_posting_batches` in 64-bit integer minor units with deterministic PostgreSQL row-level locking, serialized spending-limit enforcement, durable database idempotency reservation, HMAC-signed provider webhooks, claim/lease transactional outbox publishing, keyset-paginated reconciliation, least-privilege PostgreSQL roles, and Prometheus/Grafana observability.

> **Scope Disclosure**: External rails are simulated deterministically in-process via `SimulatorProviderAdapter` (`modules/provider_sim`, supporting delays, failures, duplicate webhooks, and `UNKNOWN` states via durable PostgreSQL `scheduled_jobs`) for testing and portfolio verification. No live bank/card networks or PCI-DSS compliance are claimed.

---

## Key Engineering Highlights

| Pillar | What NexaPay Implements |
| --- | --- |
| **Double-Entry Accounting & FX Desk** | Explicit `accounting_category` (`ASSET`, `LIABILITY`, `REVENUE`, `EQUITY`) and `normal_balance` (`DEBIT` vs `CREDIT`) per `ledger_accounts` row, plus dual-currency `FX_SELL`/`FX_BUY` posting batches through `SYSTEM_FX_LIQUIDITY:S0..S7` preserving strict per-currency zero-sum conservation (`90`-sec locked Decimal quotes across `INR`, `USD`, `EUR`, `GBP`, `SGD`, `AED`, `JPY`, `BHD`). |
| **Database-Enforced Immutability & Bounds** | PostgreSQL `BEFORE UPDATE OR DELETE` & `BEFORE TRUNCATE` triggers on `ledger_entries`, `ledger_posting_batches`, & `audit_logs`, `DEFERRABLE INITIALLY DEFERRED` commit-time batch balance & currency triggers, upper-bound/currency `CHECK` constraints, and least-privilege `nexora_migrator` / `nexora_app` / `nexora_readonly` roles. |
| **Serialized Limits & Concurrency** | Deterministic ascending `UUID` lock ordering on `wallet_balances` + row-locked `transaction_limits` (`SELECT ... FOR UPDATE`) serializing concurrent limit consumption + `8`-shard clearing accounts preventing hot-wallet contention. |
| **Durable Idempotency** | Canonical SHA-256 request hashing + atomic `INSERT ... ON CONFLICT DO NOTHING` reservation (`90`-day retention for financial operations, `24`-hour for standard operations, never purging `IN_PROGRESS`). |
| **Security, Cookies & WebSockets** | Argon2id password hashing, in-memory 15-min JWT access tokens (zero `localStorage` tokens), `HttpOnly`/`SameSite=Lax` refresh cookies + CSRF double-submit protection, `FOR UPDATE`-locked rotation with reuse family revocation, session-bound step-up tokens, and single-use opaque WebSocket tickets. |
| **Outbox Claim/Lease & Reconciliation** | `FOR UPDATE SKIP LOCKED` lease-based outbox publishing (delivering to Kafka outside DB transactions + recovering expired worker leases), webhook delivery attempt tracking & secret rotation, keyset-paginated windowed reconciliation, and stuck `UNKNOWN` settlement recovery. |
| **Realtime Consumer, Contacts & Merchant UX** | WebSocket live toast notifications & status auto-sync, `Ctrl+K` quick command/TXN search, responsive mobile navigation drawer, consolidated multi-currency net-worth valuation & 14-day SVG cashflow chart, saved trusted beneficiaries, scannable `qrcode` QR payment links & 2FA TOTP authenticator QR setup. |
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
- [Security & Threat Model](docs/security/SECURITY.md) & [Vulnerability Disclosure Policy](SECURITY.md)
- [Operations Runbook](docs/OPERATIONS.md) · [Deployment Guide](docs/DEPLOYMENT.md)
- [Failure Scenarios](docs/FAILURE_SCENARIOS.md) · [Disaster Recovery](docs/DISASTER_RECOVERY.md)
- Architecture Decision Records: [ADR-001 (Modular Monolith & Ledger)](docs/DECISIONS/ADR-001-modular-monolith-and-double-entry.md) · [ADR-002 (Locking & Posting Batches)](docs/DECISIONS/ADR-002-deterministic-locking-and-posting-batches.md) · [ADR-003 (Outbox & Scheduled Jobs)](docs/DECISIONS/ADR-003-outbox-and-scheduled-jobs.md)
- [Verification & Benchmark Report](docs/test-reports/VERIFICATION_REPORT.md) · [MIT License](LICENSE)

---

## Repository Structure

```text
payment_system/
├── backend/
│   ├── alembic/                     # Async Alembic env + frozen 0001..0006 migrations & PG triggers
│   ├── src/nexora/
│   │   ├── core/                    # Config validator, DB engine, least-privilege roles, triggers, money, security, metrics
│   │   ├── modules/                 # auth, contacts, wallet, fx, ledger, transfer, funding, withdrawal,
│   │   │                            # merchant, refund, dispute, recurring, risk, reconciliation, outbox, admin
│   │   └── workers/                 # Dedicated processes: outbox_worker, notification_worker,
│   │                                # scheduled_jobs_worker, recurring_worker, reconciler
│   └── tests/                       # Unit, Hypothesis, security, role-privilege, concurrency & migration tests
├── frontend/                        # React 19, TypeScript, Vite UI, Vitest unit tests, Playwright E2E, Nginx config
├── infrastructure/                  # Postgres role bootstrap/init scripts, Prometheus, Grafana dashboard, k6
├── docs/                            # ADRs, runbooks, Mermaid ER/Sequence diagrams, workflows, verification report
├── scripts/                         # run_local_stack.py launcher & http_benchmark.py live TCP benchmark
├── docker-compose.yml               # Local stack: Postgres 18, Redis, Kafka, migrator, API, workers, Prometheus, Grafana
└── docker-compose.prod.yml          # Hardened override: nexora_app runtime role, strict secrets, stripped internal ports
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
# 1. Configure secrets first (generate 3 independent 256-bit keys for JWT, webhooks, and MFA)
cp .env.example .env
python -c "import secrets; [print(secrets.token_hex(32)) for _ in range(3)]"
# Populate JWT_SECRET_KEY, PROVIDER_WEBHOOK_SECRET, MFA_ENCRYPTION_KEY, and DB/Redis passwords in .env

# 2. Local development / demo stack (runs migrator -> backend -> dedicated workers)
docker compose up --build

# 3. Hardened production-style override (nexora_app least-privilege DB role, fail-closed auth rate limits, stripped internal ports)
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build

# Optional windowed reconciliation & maintenance CLI:
docker compose --profile worker run --rm reconciler python -m nexora.workers.reconciler --once --window-hours 24 --strict
```

Endpoints in local dev Compose: Frontend (`http://localhost:5173`), API (`http://localhost:8000/docs`), Prometheus (`http://localhost:9090`), Grafana (`http://localhost:3000`). See [Deployment Guide](docs/DEPLOYMENT.md) for credential requirements.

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

All checks executed against real **PostgreSQL 18.4** (see full details in [Verification & Benchmark Report](docs/test-reports/VERIFICATION_REPORT.md)):

- **Ruff Lint**: `ruff check src tests alembic` -> **All checks passed!**
- **Mypy Type Check**: `mypy --config-file pyproject.toml src` -> **Success: no issues found in 106 source files**
- **Alembic Lifecycle**: `alembic upgrade head && alembic downgrade base && alembic upgrade head` (`0001` -> `0002` -> `0003` -> `0004` -> `0005` -> `0006`) -> **Passed** cleanly with least-privilege DB roles (`nexora_migrator`, `nexora_app`, `nexora_readonly`), `SYSTEM_FX_LIQUIDITY`, `beneficiaries`, `fx_quotes`, `fx_conversions`, posting batches, and immutable headers
- **Backend Automated Test Suite (`pytest -c pyproject.toml tests -v --tb=short`)**: **45 / 45 passed in 114.53s** (`0` warnings, `0` skipped, `0` failures) on migration-initialized schema (`alembic upgrade head`)
  - `100` concurrent `₹100` withdrawals against `₹1,000` balance -> **10 succeeded (`201`), 90 rejected (`409`)**, final balance `₹0.00`
  - `10 INR -> USD` + `10 USD -> INR` simultaneous bidirectional FX swaps -> **20/20 succeeded, 0 deadlocks**, with dual-currency zero-sum conservation verified across `INR`, `USD`, and `JPY`
  - Daily spending limit boundary race (`5` simultaneous requests at limit) -> **1 succeeded (`201`), 4 blocked (`403`)**
  - Concurrent partial refunds (`3` simultaneous refunds on `₹100`) -> **2 succeeded (`201`), 1 rejected (`422`)**
  - `10 A -> B` + `10 B -> A` simultaneous transfers -> **20/20 succeeded, 0 deadlocks**
  - `5`-way concurrent refresh rotation -> **1 succeeded (`200`), 4 blocked (`401`)**, `Sec-WebSocket-Protocol` single-use tickets, MFA key rotation (`mfa_previous_encryption_key`), durable `ScheduledJob` delayed webhooks, saved beneficiaries lifecycle, and direct `nexora_app`/`nexora_readonly` DB role permission checks
  - Hypothesis property-based minor-unit & zero-sum conservation tests, PostgreSQL `PostingTemplate`, `ledger_posting_batches`, header immutability & FSM triggers, and clean empty-DB Alembic migration parity test
- **Reconciliation & `UNKNOWN` Recovery CLI (`python -m nexora.workers.reconciler --once --strict`)**: **Passed (`exit 0`)**, `26` accounts audited cleanly on initial seed (`USD: 25,000=25,000`, `INR: 1,300,000=1,300,000`) and `124` accounts / `30` settlements post-E2E/benchmark (`0` discrepancies, `0` drift)
- **Frontend Suite, Build & Browser E2E**: **8 / 8 Vitest passed in `5.08s`** · **`tsc -b && vite build` succeeded in `9.70s`** (`✓ 1660 modules transformed.`) · **Playwright headless Edge Chromium E2E `1 / 1 passed (17.2s)`** (covering FX exchange, saved contacts, scannable QR PNG checkout, Dashboard cashflow SVG & portfolio valuation, and full session safety)
- **Live 2-Worker TCP HTTP Benchmark (`scripts/http_benchmark.py`)**: `0` errors across `wallet_reads_100` (`21.27 RPS`; warm baseline `134.13 RPS`), `shared_wallet_transfers` (`1`/`10`/`24` concurrency), and `independent_wallet_transfers` (`1`/`10`/`50`/`100` concurrency against single hot recipient)
