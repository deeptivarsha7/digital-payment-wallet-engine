# NexaPay (Nexora Engine) — Demo Acceptance Script

> **Disclosure**: All funds, bank/card payment methods, FX rates, and settlements demonstrated in this script operate in **SIMULATED RAIL MODE** using PostgreSQL ledger accounts. No real banking, UPI, or card networks are connected.

This acceptance walkthrough implements **SRS Appendix C** end-to-end.

## Step-by-Step Verification Sequence

1. **Start Clean Local Stack**:
   ```powershell
   cp .env.example .env
   docker compose up --build -d
   # Or run local Postgres + Vite + API:
   .\backend\.venv\Scripts\python.exe .\scripts\run_local_stack.py
   ```
   Confirm `/health/live` returns `{"status": "ok"}` and `/health/ready` shows `"database": "connected"` and `"provider_mode": "simulator"`.

2. **Register Two Synthetic Users & Verify Contacts**:
   - Open `http://localhost:5173/auth/register` -> register User A (with initial INR wallet) and User B (set a `@handle`).
   - Verify emails via OTP (`Security & Profile` or `/api/v1/auth/verify-otp`), promoting `kyc_tier` cleanly to `VERIFIED`.

3. **Inspect Initial Wallet Balances & Ledger State**:
   - Navigate to `Wallets` (`/wallets`) -> inspect `Available`, `Held`, and `Total` projections plus per-wallet limits.

4. **Execute Atomic P2P Transfer & Double-Entry Proof**:
   - Navigate to `Send Money` (`/send`) -> transfer `₹1,000.00` from User A to User B (`@handle`, phone, email, or scanned QR).
   - Open the generated transaction detail link (`/transactions/{id}`) -> confirm:
     - `LedgerPostingBatch` phase (`TRANSFER`).
     - `∑ DEBIT == ∑ CREDIT` badge and balanced rows (`WALLET_AVAILABLE` debit vs credit).
     - `TransactionStateHistory` (`CREATED -> SUCCEEDED`).

5. **Idempotent Retry Replay vs Payload Mismatch Rejection**:
   - Using browser devtools / API client, replay `POST /api/v1/transfers` with the exact same `Idempotency-Key` and payload -> verify HTTP `201` with `"idempotent_replay": true` and **zero extra ledger entries**.
   - Replay the same `Idempotency-Key` with a different `amount_minor` -> verify HTTP `422 (IDEMPOTENCY_PAYLOAD_MISMATCH)`.

6. **Verify Overdraft & Direct Projection Protection**:
   - Attempt to transfer or withdraw more than `available_balance_minor` -> rejected (`409 INSUFFICIENT_FUNDS`).
   - Execute concurrent withdrawal stress test (`pytest tests/test_transfers_concurrency.py -k 100`) -> `10` succeed, `90` fail (`409`), final balance `₹0.00`.

7. **Simulate Withdrawal Hold Lifecycle (`SUCCESS`, `FAIL`, `TIMEOUT/UNKNOWN`)**:
   - In `Withdraw to Bank` (`/withdraw`), run:
     - `Bank Decline` -> balance moves Available -> Held -> auto-`RELEASED` back to Available (`status: FAILED`).
     - `Gateway Timeout` -> fund remains locked in `Held` (`status: UNKNOWN`, `hold_status: ACTIVE`).
     - `Instant Bank Confirmation` -> hold `CAPTURED` into `SYSTEM_EXTERNAL_WITHDRAWAL`.

8. **Trigger Reconciliation & Recover Evidence-Validated `UNKNOWN` Transaction**:
   ```bash
   python -m nexora.workers.reconciler --once --strict
   ```
   - Trigger or simulate terminal provider callback/evidence and run recovery/reconciliation -> confirm `UNKNOWN` resolves strictly via matching `provider_transactions` evidence and discrepancies close (`exit 0`).

9. **Refunds, Disputes, Payment Requests & Split Bills**:
   - On `Request Money & Split Bills` (`/requests`), split an uneven `₹1,000.01` bill -> verify exact minor-unit conservation (`100001` paise total) and `Accept & Pay` -> raise `Dispute` -> issue partial `Refund` (`Refunds`).

10. **Outbox Delivery, WebSocket Notifications & Observability**:
    - Trigger transfers/requests with notifications open -> verify real-time WebSocket toast + persisted `Notifications` bell (`/notifications`).
    - Open `http://localhost:9090` (Prometheus) and `http://localhost:3000` (Grafana) to confirm `nexapay` HTTP/ledger/outbox metrics.

11. **Admin RBAC, Dual-Control Maker-Checker & Privilege Separation**:
    - Sign in as `ADMIN` / `SUPER_ADMIN` -> open `Admin Console` (`/admin`) -> complete step-up verification -> test Maker-Checker approval request & separate checker execution.
    - Verify `nexora_app` cannot `UPDATE wallet_balances` or `ledger_entries`, while `nexora_readonly` cannot query credential hashes (`pytest tests/test_srs_blueprint.py tests/test_audit_stage2.py`).
