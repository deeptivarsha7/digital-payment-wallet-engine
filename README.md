# NexaPay (Nexora Engine) — Digital Wallet & Double-Entry Ledger Engine

**One Tap. Infinite Possibilities.** *A smarter payment experience.*

NexaPay (powered by the **Nexora** modular-monolith Python engine in `backend/src/nexora`) is a production-inspired digital wallet platform and append-only double-entry accounting system built with **Python 3.12, FastAPI, SQLAlchemy 2.0 (`asyncio` + `asyncpg`), PostgreSQL 18, Redis, Kafka, React 19, TypeScript, and Vite**. Every balance movement is recorded as balanced, immutable debit/credit ledger entries grouped into `ledger_posting_batches` in 64-bit integer minor units with deterministic PostgreSQL row-level locking, serialized spending-limit enforcement, durable database idempotency reservation, HMAC-signed provider webhooks, claim/lease transactional outbox publishing, keyset-paginated reconciliation, least-privilege PostgreSQL roles, and Prometheus/Grafana observability.

> **Scope Disclosure**: External rails are simulated deterministically in-process via `SimulatorProviderAdapter` (`modules/provider_sim`, supporting delays, failures, duplicate webhooks, and `UNKNOWN` states via durable PostgreSQL `scheduled_jobs`) for testing and portfolio verification. No live bank/card networks or PCI-DSS compliance are claimed.

---

## Key Engineering Highlights

| Pillar | What NexaPay Implements |
| --- | --- |
| **Double-Entry Accounting & FX Desk** | Explicit `accounting_category` (`ASSET`, `LIABILITY`, `REVENUE`, `EQUITY`) and `normal_balance` (`DEBIT` vs `CREDIT`) per `ledger_accounts` row, plus dual-currency `FX_SELL`/`FX_BUY` posting batches through `SYSTEM_FX_LIQUIDITY:S0..S7` preserving strict per-currency zero-sum conservation (`90`-sec locked Decimal quotes across `INR`, `USD`, `EUR`, `GBP`, `SGD`, `AED`, `JPY`, `BHD`). |
| **Database-Enforced Immutability & Bounds** | PostgreSQL `BEFORE UPDATE OR DELETE` & `BEFORE TRUNCATE` triggers on `ledger_entries`, `ledger_posting_batches`, `wallet_balances`, & `audit_logs`, `DEFERRABLE INITIALLY DEFERRED` commit-time batch balance & ledger-to-projection parity triggers, upper-bound/currency `CHECK` constraints, least-privilege `nexora_migrator` / `nexora_app` / column-restricted `nexora_readonly` roles, and `SECURITY DEFINER` projection helpers (`fn_init_wallet_balance_projection`, `fn_apply_wallet_balance_projection`). |
| **Serialized Limits & Concurrency** | Deterministic ascending `UUID` lock ordering on `wallet_balances` + row-locked `transaction_limits` (`SELECT ... FOR UPDATE`) serializing concurrent limit consumption + `8`-shard clearing accounts preventing hot-wallet contention. |
| **Durable Idempotency** | Canonical SHA-256 request hashing + atomic `INSERT ... ON CONFLICT DO NOTHING` reservation (`90`-day retention for financial operations, `24`-hour for standard operations, never purging `IN_PROGRESS`). |
| **Security, Cookies & WebSockets** | Argon2id password hashing, in-memory 15-min JWT access tokens with `kid` key rotation, `HttpOnly`/`SameSite=Lax` refresh cookies + CSRF double-submit protection, `FOR UPDATE`-locked rotation with reuse family revocation, session-bound step-up tokens, anti-replay TOTP (`last_totp_step`) + HMAC recovery codes, HMAC OTP lockout & E.164 phone validation, dual-control Maker-Checker admin approvals, explicit `wallet.frozen_by` freeze enforcement, and single-use opaque WebSocket tickets. |
| **Risk, Limits & Production Hardening** | Business-timezone (`Asia/Kolkata`) atomic `TransactionLimit` usage counters, `BASIC`/`VERIFIED`/`FULL` KYC tier caps, non-dev simulator gating (`PROVIDER_SIMULATOR_DISABLED`), trusted-proxy client IP & Nginx/Redis rate limiting, masked PII/wildcard-escaped `/users/lookup`, calendar-aware recurring advance, and PostgreSQL `lock_timeout`/`statement_timeout` + retryable `503` contention handling. |
| **Outbox Claim/Lease & Reconciliation** | `FOR UPDATE SKIP LOCKED` lease-based outbox publishing (delivering to Kafka outside DB transactions + recovering expired worker leases), malformed-event consumer resilience, webhook delivery attempt tracking & secret rotation, keyset-paginated `REPEATABLE READ` reconciliation, and stuck `UNKNOWN` settlement recovery. |
| **Realtime Consumer, QR & Everyday Wallet UX** | `@pay_handle`, phone, email, wallet-ref (`NXW-...`) & QR payment resolution, Personal Receive QR PNG & `jsqr` camera/image/payload Scan & Pay, opt-in Wallet Transaction PIN (5-attempt lockout), Split Bills & Reminders, auto-provisioned active currency receive vaults, linked bank default/remove, 80%/100% category budget alerts, 3-failure autopay auto-pause, `PENDING`/`UNKNOWN` `/sync-status`, live limit usage bars, printable receipts, persistent `sessionStorage` idempotency guard, WebSocket notifications, `Ctrl+K` command palette, route-level `React.lazy` bundles, installable web-shell `manifest.webmanifest` (online-only financial mutations) & 14-day SVG cashflow analytics. |
| **Observability & DevOps** | Fail-closed production config validation (`REDIS_ENABLED=true`, strict secret separation), structured JSON logs with `X-Request-ID` propagated to `OutboxEvent` & `AuditLog`, route-template Prometheus `/metrics` (bearer-protected via `METRICS_TOKEN`), worker heartbeat tracking (`/health/workers`), Grafana dashboard, multi-stage split runtime/dev Docker images (`--proxy-headers`, CSP Nginx config), PostgreSQL 18 Compose stack, `python -m nexora.workers.reconciler`, and hardened GitHub Actions CI (`ruff`, `mypy`, `pip-audit`, `npm audit`, Alembic `0001..0011`, `pytest` + Hypothesis, Kafka broker integration, Docker/Compose validation & Playwright E2E). |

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
- [Operations & Secret Rotation Runbook](docs/OPERATIONS.md) · [Deployment & Connection Budget Guide](docs/DEPLOYMENT.md)
- [Requirements Traceability, Feature & Idempotency Matrices](docs/TRACEABILITY_MATRIX.md) · [Demo Acceptance Script](docs/DEMO_ACCEPTANCE_SCRIPT.md)
- [Failure Scenarios](docs/FAILURE_SCENARIOS.md) · [Disaster Recovery](docs/DISASTER_RECOVERY.md)
- [API Spec](docs/api/API_SPEC.md) · [OpenAPI 3.1 JSON](docs/api/openapi.json) · [Architecture](docs/architecture/ARCHITECTURE.md) · [Financial Invariants](docs/FINANCIAL_INVARIANTS.md)
- [PostgreSQL Schema](docs/database/SCHEMA.md) · [Security Design](docs/security/SECURITY.md) · [Threat Model](docs/THREAT_MODEL.md)
- [Payment Workflows](docs/workflows/PAYMENT_WORKFLOWS.md) · [Traceability Matrix](docs/TRACEABILITY_MATRIX.md)
- [Operations & Runbook](docs/OPERATIONS.md) · [Deployment Guide](docs/DEPLOYMENT.md) · [Demo Acceptance Script](docs/DEMO_ACCEPTANCE_SCRIPT.md)
- [Failure Scenarios](docs/FAILURE_SCENARIOS.md) · [Disaster Recovery](docs/DISASTER_RECOVERY.md)
- Architecture Decision Records: [ADR-001](docs/DECISIONS/ADR-001-modular-monolith-and-double-entry.md) · [ADR-002](docs/DECISIONS/ADR-002-deterministic-locking-and-posting-batches.md) · [ADR-003](docs/DECISIONS/ADR-003-outbox-and-scheduled-jobs.md) · [ADR-004](docs/DECISIONS/ADR-004-postgresql-sor-vs-redis-ephemeral.md) · [ADR-005](docs/DECISIONS/ADR-005-idempotency-semantics-and-retention.md) · [ADR-006](docs/DECISIONS/ADR-006-provider-adapter-and-simulator-boundary.md) · [ADR-007](docs/DECISIONS/ADR-007-balance-projection-ownership-and-write-restrictions.md) · [ADR-008](docs/DECISIONS/ADR-008-database-role-separation.md) · [ADR-009](docs/DECISIONS/ADR-009-auth-sessions-csrf-and-mfa-keys.md) · [ADR-010](docs/DECISIONS/ADR-010-reconciliation-checkpoints-and-exceptions.md) · [ADR-011](docs/DECISIONS/ADR-011-integer-minor-units-and-rounding.md) · [ADR-012](docs/DECISIONS/ADR-012-future-sharding-and-saga-orchestration.md)
- [Verification & Benchmark Report](docs/test-reports/VERIFICATION_REPORT.md) · [MIT License](LICENSE)

---

## Repository Structure

```text
payment_system/
├── backend/
│   ├── alembic/                     # Async Alembic env + frozen 0001..0008 migrations & PG triggers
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

- **Ruff Lint**: `ruff check backend` -> **All checks passed!**
- **Mypy Type Check**: `mypy --config-file backend/pyproject.toml backend/src` -> **Success: no issues found in 119 source files**
- **Dependency Security Scans**: `pip-audit --local` (`cryptography>=50.0.0,<52.0` clear; 1 transitive upstream advisory on `pillow 13.0.0` `CVE-2026-137940` pending upstream patch release) · `npm audit --omit=dev --audit-level=high` -> **found 0 vulnerabilities**
- **Alembic Lifecycle**: `alembic upgrade head` (`0001` -> ... -> `0010_complete_srs_platform` -> `0011_srs_v2_completeness`) -> **Passed** cleanly with least-privilege DB roles (`nexora_migrator`, `nexora_app`, column-restricted `nexora_readonly`), trusted projection functions + deferred ledger-parity trigger (`0009`), versioned `fee_policies`, two-step `payment_intents` (`HOLD`/`HOLD_CAPTURE`/`HOLD_RELEASE`), `WalletStatus.REVIEW`, `support_cases`/`support_case_notes`, `notification_preferences`, `reconciliation_checkpoints`, `worker_heartbeats`, `@pay_handle` / PIN lockout / `is_default` / `split_group_id` / autopay failure tracking, `SYSTEM_FX_LIQUIDITY`, `beneficiaries`, `fx_quotes`, `fx_conversions`, posting batches, immutable headers, KYC tiers, `frozen_by`, MFA recovery/replay columns, business-TZ atomic limit counters, `(provider_name, provider_event_id)` webhooks, `RISK_OFFICER`/`APPROVER` RBAC roles, dual-actor Maker-Checker actions (`HIGH_VALUE_REFUND`, `PROVIDER_SECRET_ROTATE`), and `disputes.evidence_items`
- **Backend Automated Test Suite (`pytest -c .\backend\pyproject.toml .\backend\tests -v --tb=short`)**: **77 / 77 passed in 383.60s (`0:06:23`)** (`0` skipped, `0` failures) on migration-initialized schema (`alembic upgrade head`) with lifespan-aware ASGI fixtures
  - `100` concurrent `₹100` withdrawals against `₹1,000` balance -> **10 succeeded (`201`), 90 rejected (`409`)**, final balance `₹0.00`
  - `10 INR -> USD` + `10 USD -> INR` simultaneous bidirectional FX swaps -> **20/20 succeeded, 0 deadlocks**, with dual-currency zero-sum conservation verified across `INR`, `USD`, and `JPY`
  - Daily spending limit boundary race (`5` simultaneous requests at limit) -> **1 succeeded (`201`), 4 blocked (`403`)**
  - Concurrent partial refunds (`3` simultaneous refunds on `₹100`) -> **2 succeeded (`201`), 1 rejected (`422`)**
  - `10 A -> B` + `10 B -> A` simultaneous transfers -> **20/20 succeeded, 0 deadlocks**
  - `5`-way concurrent refresh rotation -> **1 succeeded (`200`), 4 blocked (`401`)**, `Sec-WebSocket-Protocol` single-use tickets, MFA key rotation (`mfa_previous_encryption_key`), durable `ScheduledJob` delayed webhooks, saved beneficiaries lifecycle, and direct `nexora_app`/column-restricted `nexora_readonly` DB role permission checks
  - Everyday wallet invariants (`test_real_wallet_features.py`): Transaction PIN challenge/lockout + MFA non-bypass, `@handle`/phone resolution + auto-provisioned recipient currency vault, integer-conserving uneven Bill Split & reminders, linked payment method default promotion/deletion, 85%/105% category budget alerts, 3-failure autopay auto-pause, and delayed `/sync-status` recovery
  - Production security & correctness hardening (`test_security_hardening_audit.py` & `test_srs_blueprint.py`): `nexora_app` `wallet_balances` direct DML blocking & deferred ledger-parity trigger proof, fail-closed `redis_enabled=True` non-dev validation, JWT `kid` + webhook key rotation, `X-Request-ID` propagation into `OutboxEvent`, mandatory PR/split/accept idempotency + decline/cancel replay, serialized outgoing velocity across all outgoing operation types, fail-closed `403 LIVE_PROVIDER_NOT_CONFIGURED` outside dev, masked/wildcard-escaped `/users/lookup`, MFA hijack/replay blocking + recovery codes, OTP lockout + multi-wallet user-wide KYC caps, payment-request create/accept idempotency & concurrent accept-vs-cancel serialization, `428` admin step-up + Maker-Checker dual control, explicit `frozen_by` unfreeze guard, protected `/metrics` template labels, shared evidence recovery validation, `REPEATABLE READ` recon, and `seed_demo_data()` production guard
  - Hypothesis property-based minor-unit & zero-sum conservation tests, PostgreSQL `PostingTemplate`, `ledger_posting_batches`, header immutability & FSM triggers, clean empty-DB Alembic migration parity test, and CI real-broker Kafka produce/dedup suite (`backend/integration/test_kafka_broker.py`)
  - SRS v2.0 Completeness & Governance Suite (`test_srs_v2_completeness.py`, `0011_srs_v2_completeness`): active + previous webhook HMAC secret rotation (`PRIMARY`/`PREVIOUS` key-slot tracking), `RISK_OFFICER`/`APPROVER` RBAC negative matrix, dual-control `HIGH_VALUE_REFUND` & `PROVIDER_SECRET_ROTATE` with `maker_user_id`/`checker_user_id`/`requested_at`/`decided_at`/`correlation_id` audit enrichment, `GET /funding/{id}` & `/funding-intents/{id}`, `POST /withdrawals/{id}/cancel` (`PENDING` hold release + `UNKNOWN` refusal), `POST /payment-requests/bill-splits`, `POST /payments/{id}/refunds`, `Dispute` JSONB `evidence_items` + XSS URI validation, Kafka envelope `occurred_at`/`data` + `OUTBOX_OLDEST_PENDING_AGE_SECONDS`, frontend `BroadcastChannel` session sync (`hooks/useAuthSync.ts`), extended multi-VU `k6` concurrency ladder, ADRs `011`–`012`, and synced `docs/api/openapi.json` (`131` paths)
- **Reconciliation & `UNKNOWN` Recovery CLI (`python -m nexora.workers.reconciler --once --strict`)**: **Passed (`exit 0`)**, `0` discrepancies and `0` drift post-E2E across `169` accounts (`USD: 25,702=25,702`, `INR: 1,875,000=1,875,000`, `4` matched provider settlements)
- **Frontend Suite, Build & Browser E2E**: **12 / 12 Vitest passed in `5.95s`** (`357ms` tests) · **`tsc -b && vite build` succeeded in `11.51s`** (`✓ 1672 modules transformed.`, `308.56 kB` main bundle / `96.62 kB` gzip across modular `frontend/src/features/*` route-level `React.lazy` bundles) · **Playwright headless Edge Chromium E2E `1 / 1 passed (56.1s test; 1.1m total)`** (covering Receive QR PNG, `SIMULATED RAIL MODE` clarity, persistent `sessionStorage` idempotency keys, FX exchange, saved contacts, scannable QR PNG checkout, Dashboard cashflow SVG & portfolio valuation, Wallet Transaction PIN `428` verification flow, and sign-out)
- **Live 2-Worker TCP HTTP Benchmark (`scripts/http_benchmark.py`, baseline prior run; multi-VU financial k6 script in `infrastructure/k6/load-test.js`)**: `0` errors across `wallet_reads_100` (`21.27 RPS`; warm baseline `134.13 RPS`), `shared_wallet_transfers` (`1`/`10`/`24` concurrency), and `independent_wallet_transfers` (`1`/`10`/`50`/`100` concurrency against single hot recipient)
