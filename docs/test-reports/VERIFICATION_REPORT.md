# NexaPay (Nexora Engine) — Test & Benchmark Verification Report

**Test Environment**: Windows 11, Python 3.12.10, FastAPI, SQLAlchemy 2.0 (Async + `asyncpg`), PostgreSQL 18.4, Node.js, Vite 6.4.6.

## Automated Verification Summary
- **Backend Test Suite (`pytest -v --tb=short`)**: **20 / 20 passed in 24.99s** (0 skipped, 0 failures) against PostgreSQL 18.4
- **Code Linting (`ruff check src tests alembic`)**: **All checks passed**
- **Alembic Migration Lifecycle (`0001_initial_nexora` -> `0002_hardening_invariants` -> `base` -> `head`)**: **Passed** cleanly with database triggers & constraints
- **Standalone Maintenance Worker (`python -m nexora.workers.reconciler --once --strict`)**: **Passed (`exit 0`)**, verified `1,300,000` minor INR debits = `1,300,000` minor INR credits, `0` unbalanced transactions, `0` balance-projection mismatches, `0` negative user balances across `16` accounts
- **Frontend TypeScript + Vite Production Build (`npx tsc --noEmit && npm run build`)**: **Succeeded in 4.88s** (`✓ 1604 modules transformed`, `dist/assets/index-Ddpfw2hL.js` `422.48 kB` / `118.17 kB` gzip)

## Concurrency Benchmark (`python -m tests.load_test`)
Measured via single-process `httpx` ASGITransport against live PostgreSQL 18.4 under heavy lock contention on shared accounts:
- **100 Concurrent Balance Reads**: `total=4.564s`, `tps=21.9`, `p50=4096.7ms`, `p95=4327.4ms`
- **40 Concurrent Step-Up Verified P2P Transfers**: `total=6.395s`, `tps=6.3`, `p50=4976.9ms`, `p95=6159.4ms`

## Verified Test Suites (`backend/tests/`)
1. **Unit Core (`test_unit_core.py`)**: Minor-unit currency precision (`INR`, `JPY`, `BHD`), Argon2id hashing, transaction state machine rules, HMAC-SHA256 `timestamp.body` webhook signatures & replay window checks, canonical SHA-256 idempotency hashing, production security posture validators, and in-memory velocity counting.
2. **Auth & Security (`test_auth_security.py`)**: Rotating refresh tokens + token-reuse family revocation, TOTP MFA verification, 5-attempt lockout, IDOR prevention across wallets, RBAC admin isolation, forged webhook rejection (`401`), security HTTP headers, freeze + step-up (`428`) unfreeze.
3. **Database Ledger Invariants & Accounting Model (`test_ledger_wallet.py`)**: Multi-currency wallet creation (`JPY` 0-decimal), PostgreSQL `DEFERRABLE INITIALLY DEFERRED` trigger (`trg_verify_balanced_ledger_tx`) rejecting unbalanced transactions and cross-currency mismatches at commit, posted empty-transaction trigger (`trg_verify_posted_tx_has_entries`), `BEFORE UPDATE OR DELETE` immutability trigger blocking ledger entry tampering, and `ASSET` (`DEBIT`-normal) vs `LIABILITY` (`CREDIT`-normal) balance projection integrity.
4. **Concurrency & Idempotency (`test_transfers_concurrency.py`)**:
   - **100 Concurrent Withdrawals**: ₹1,000 initial balance with 100 simultaneous ₹100 withdrawal requests -> **exactly 10 succeeded (`201`), 90 failed (`409 INSUFFICIENT_FUNDS`), final available & held balances ₹0.00**, ledger verified consistent.
   - **Two-Way Simultaneous Transfers**: 10 concurrent `A -> B` + 10 concurrent `B -> A` transfers -> 20/20 succeeded with zero deadlocks via sorted `UUID` row-locking.
   - **10-Way Concurrent Duplicate Requests**: Same `Idempotency-Key` -> executed once, replayed 9 times; mismatched payload rejected with `422 IDEMPOTENCY_PAYLOAD_MISMATCH`.
5. **Holds, Webhooks & Risk (`test_funding_withdrawal_webhooks.py`)**: Hold release on simulated payout failure, duplicate webhook deduplication, out-of-order transition rejection, signed webhook `amount_minor` mismatch rejection (`409`), `428` step-up risk challenge & verified retry, frozen wallet transfer block.
6. **Merchants, Refunds, Disputes & Recurring (`test_merchants_refunds_disputes_recurring.py`)**: QR payment links, multiple partial refunds with remaining-amount cap, merchant settlement, PDF receipts (`reportlab`), CSV statements, spending analytics, payment requests, disputes, period-idempotent recurring transfers.
7. **Outbox, Reconciliation, Reversals & Governance (`test_outbox_recon_e2e.py`)**: Transactional outbox survival during simulated Kafka outage, idempotent consumer deduplication, full 10-operation end-to-end scenario including discrepancy detection/recovery, internal ledger-vs-projection & negative-balance audit (`ledger_integrity`), spent-money admin reversal rejection (`409 INSUFFICIENT_FUNDS` + audit log), and expired idempotency key cleanup.
