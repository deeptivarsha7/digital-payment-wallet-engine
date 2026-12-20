# NexaPay (Nexora Engine) — Test & Benchmark Verification Report

**Test Environment**: Windows 11, Python 3.12.10, FastAPI, SQLAlchemy 2.0 (Async + `asyncpg`), PostgreSQL 18.4, React 19, Vite 6.4.6.

## Automated Verification Summary
- **Backend Test Suite (`pytest -v --tb=short`)**: **24 / 24 passed in 24.33s** (0 skipped, 0 failures, 0 warnings) against PostgreSQL 18.4
- **Static Type Checking (`mypy src`)**: **Success: no issues found in 88 source files**
- **Code Linting (`ruff check src tests alembic`)**: **All checks passed**
- **Alembic Migration Lifecycle (`0001_initial_nexora` -> `0002_hardening_invariants` -> `0003_audit_remediation` -> `base` -> `head`)**: **Passed** cleanly with triggers, overflow bounds & currency constraints
- **Standalone Maintenance Worker (`python -m nexora.workers.reconciler --once --strict`)**: **Passed (`exit 0`)**, verified `1,300,000` minor INR debits = `1,300,000` minor INR credits, `0` unbalanced transactions, `0` balance-projection mismatches, `0` negative user balances across `16` accounts
- **Frontend Tests (`npm test`)**: **4 / 4 passed** (Vitest + jsdom: deterministic string decimal `toMinor`, memory-only auth, single-flight `X-CSRF-Token` cookie refresh, `ApiError` extraction)
- **Frontend TypeScript + Vite Production Build (`npx tsc --noEmit && npm run build`)**: **Succeeded in 11.51s** (`✓ 1605 modules transformed`, `dist/assets/index-CuM5nneE.js` `425.44 kB` / `119.10 kB` gzip)

## Concurrency Benchmark (`python -m tests.load_test`)
Measured via single-process `httpx` ASGITransport against PostgreSQL 18.4 under heavy lock contention on shared accounts (run prior to final test/doc additions; multi-process k6 load profile available in `infrastructure/k6/load-test.js`):
- **100 Concurrent Balance Reads**: `total=4.564s`, `tps=21.9`, `p50=4096.7ms`, `p95=4327.4ms`
- **40 Concurrent Step-Up Verified P2P Transfers**: `total=6.395s`, `tps=6.3`, `p50=4976.9ms`, `p95=6159.4ms`

## Verified Test Suites (`backend/tests/` & `frontend/src/__tests__/`)
1. **Unit & Property Core (`test_unit_core.py`)**: Minor-unit currency precision (`INR`, `JPY`, `BHD`), Hypothesis property-based tests for minor-unit conversion & multi-leg ledger conservation, Argon2id hashing, transaction FSM transitions, HMAC-SHA256 `timestamp.body` webhook signatures & replay window checks, canonical SHA-256 idempotency hashing, fail-closed production secret posture validation, and in-memory velocity tracking.
2. **Auth, Cookie Sessions & Tickets (`test_auth_security.py`)**: `HttpOnly` + `SameSite=Lax` refresh cookies (zero `refresh_token` in JSON body), double-submit `X-CSRF-Token` rejection (`403`), rotating refresh tokens + reuse family revocation, **5-way concurrent tab refresh rotation** (`1` succeeds `200`, `4` rejected `401`), session-bound step-up tokens rejecting cross-session replay (`401 STEP_UP_SESSION_MISMATCH`), single-use WebSocket ticket consumption/replay rejection, TOTP MFA, 5-attempt lockout, IDOR & RBAC isolation, forged webhook rejection (`401`), and security headers.
3. **Database Ledger Invariants & Accounting Model (`test_ledger_wallet.py`)**: Multi-currency wallet creation (`JPY`), `DEFERRABLE` commit trigger rejecting unbalanced transactions & cross-currency mismatches, `trg_verify_posted_tx_has_entries`, `BEFORE UPDATE OR DELETE OR TRUNCATE` immutability triggers (`ledger_entries` & `audit_logs`), DB-level `10^14` overflow & supported-currency `CHECK` constraints, and `ASSET` (`DEBIT`-normal) vs `LIABILITY` (`CREDIT`-normal) balance projection consistency.
4. **Concurrency, Spending Limits & Partial Refunds (`test_transfers_concurrency.py`)**:
   - **100 Concurrent Withdrawals**: ₹1,000 balance with 100 simultaneous ₹100 withdrawals -> **10 succeeded (`201`), 90 failed (`409 INSUFFICIENT_FUNDS`)**, final balance `₹0.00`.
   - **Two-Way Simultaneous Transfers**: 10 `A -> B` + 10 `B -> A` transfers -> `20/20` succeeded with zero deadlocks.
   - **Concurrent Daily Spending Limit Boundary**: `TransactionLimit FOR UPDATE` serialization at `daily_limit_minor = ₹100.00` with `₹90.00` already spent -> `5` simultaneous `₹10.00` transfers produce **strictly `1` succeeded (`201`) and `4` rejected (`403 DAILY_LIMIT_EXCEEDED`)**.
   - **Concurrent Partial Refunds**: `3` simultaneous `₹40.00` refunds against `₹100.00` payment -> **strictly `2` succeeded (`201`) and `1` rejected (`422 REFUND_EXCEEDS_REMAINING`)**.
   - **10-Way Concurrent Duplicate Requests**: Same `Idempotency-Key` executed once, replayed 9 times; mutated payload rejected (`422`).
5. **Holds, Webhooks & Risk (`test_funding_withdrawal_webhooks.py`)**: Hold release on bank decline, duplicate webhook deduplication, out-of-order transition rejection, signed webhook `amount_minor` mismatch rejection (`409`), `428` step-up risk challenge & verified retry, frozen wallet transfer block.
6. **Merchants, Refunds, Disputes & Recurring (`test_merchants_refunds_disputes_recurring.py`)**: QR payment links, merchant settlement, PDF receipts (`reportlab`), CSV statements, spending analytics, payment requests, disputes, period-idempotent recurring transfers with `SAVEPOINT` isolation.
7. **Outbox Leases, Retention, `UNKNOWN` Recovery & Reconciliation (`test_outbox_recon_e2e.py`)**: Decoupled claim/lease outbox survival under simulated Kafka outage, crashed-worker expired lease recovery, idempotent consumer deduplication, 90-day financial idempotency retention (`IN_PROGRESS` protection), `recover_stuck_unknown_transactions` keeping `PENDING` withdrawal holds intact until confirmed terminal provider state, keyset-paginated reconciliation & ledger-vs-projection audit, and spent-money admin reversal rejection (`409 INSUFFICIENT_FUNDS`).
