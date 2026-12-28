# NexaPay (Nexora Engine) — Requirements Traceability, Feature & Idempotency Matrices

## 1. Functional Requirements Traceability (`FR-*`)

| Req ID | Priority | Requirement Summary | Primary Code Modules & Symbols | Verified Test Coverage |
| --- | --- | --- | --- | --- |
| `FR-AUTH-01` | P0 | Register & authenticate users with strong password hashing | `modules/auth/router.py`, `core/security.py` (`hash_password`, `verify_password`) | `test_auth_security.py` |
| `FR-AUTH-02` | P0 | Short-lived access tokens (`kid`) + rotating refresh tokens & family reuse revocation | `modules/auth/router.py` (`/refresh`), `core/security.py` (`create_access_token`, `decode_access_token`) | `test_auth_security.py`, `test_srs_blueprint.py` |
| `FR-AUTH-03` | P0 | `HttpOnly` / `SameSite` / `Secure` refresh cookies + double-submit `X-CSRF-Token` | `modules/auth/router.py`, `frontend/src/services/api.ts` | `test_auth_security.py`, `payment_and_auth.test.ts` |
| `FR-AUTH-04` | P1 | TOTP MFA (encrypted at rest + anti-replay), recovery codes & session revocation on reset | `modules/auth/router.py`, `core/security.py` (`encrypt_mfa_secret`, `generate_recovery_codes`) | `test_migrations_and_audit.py`, `test_audit_stage2.py`, `test_security_hardening_audit.py` |
| `FR-AUTH-05` | P0 | Session-bound step-up auth (`X-Step-Up-Token`) & Transaction PIN (`X-Transaction-PIN`) | `modules/auth/dependencies.py`, `modules/auth/pin_service.py` | `test_auth_security.py`, `test_real_wallet_features.py`, `test_security_hardening_audit.py` |
| `FR-USER-01` | P1 | User profile, masked `/users/lookup` (`ILIKE` escaped), contacts & beneficiaries | `modules/user/router.py`, `modules/contacts/router.py` | `test_flagship_features.py`, `test_security_hardening_audit.py` |
| `FR-WAL-01` | P0 | Multi-currency wallet provisioning + `WALLET_AVAILABLE`/`WALLET_HELD` & limits | `modules/wallet/service.py`, `core/money.py` | `test_ledger_wallet.py`, `test_real_wallet_features.py` |
| `FR-WAL-02` | P0 | Explicit available/held/total balances derived from ledger & write-restricted projection | `modules/wallet/service.py`, `core/db_triggers.py`, `core/db_roles.py` | `test_ledger_wallet.py`, `test_srs_blueprint.py` |
| `FR-WAL-03` | P0 | Wallet freeze/suspend/review/unfreeze with explicit `frozen_by` (`OWNER`/`ADMIN`/`SYSTEM`) | `modules/wallet/router.py`, `modules/admin/router.py`, `modules/risk/service.py` | `test_funding_withdrawal_webhooks.py`, `test_security_hardening_audit.py`, `test_srs_complete_features.py` |
| `FR-WAL-04` | P0 | Keyset cursor pagination, authorized ledger entry history, state history & PDF/JSON receipts + CSV statements | `modules/transaction/router.py`, `core/pagination.py` | `test_merchants_refunds_disputes_recurring.py`, `test_srs_complete_features.py` |
| `FR-LED-01` | P0 | Balanced double-entry `LedgerPostingBatch` & two-step `HOLD`/`HOLD_CAPTURE`/`HOLD_RELEASE` templates | `modules/ledger/service.py` (`post_double_entry_transaction`), `modules/ledger/invariants.py` | `test_ledger_wallet.py`, `test_audit_stage2.py`, `test_srs_complete_features.py` |
| `FR-LED-02` | P0 | Signed 64-bit integer minor units; `StrictMoneyMinor` rejects binary JSON floats/booleans | `core/money.py` (`parse_major_to_minor`, `StrictMoneyMinor`), `frontend/src/components/StatusBadge.tsx` | `test_unit_core.py`, `test_migrations_and_audit.py`, `test_srs_complete_features.py`, `payment_and_auth.test.ts` |
| `FR-LED-03` | P0 | Append-only `ledger_entries`, `ledger_posting_batches`, `audit_logs`, immutable TX headers | `core/db_triggers.py`, `core/db_roles.py` | `test_ledger_wallet.py`, `test_audit_stage2.py`, `test_srs_blueprint.py` |
| `FR-LED-04` | P0 | Currency, account ownership, negative balance & ledger-to-projection parity enforcement | `core/db_triggers.py`, `modules/ledger/invariants.py` | `test_migrations_and_audit.py`, `test_srs_blueprint.py` |
| `FR-TRF-01` | P0 | Idempotent P2P transfers by `@handle`, phone, email, UUID or QR payload | `modules/transfer/router.py`, `modules/transfer/service.py` | `test_transfers_concurrency.py`, `test_real_wallet_features.py` |
| `FR-TRF-02` | P0 | Block self-transfer, overdraft, currency mismatch & frozen sender/recipient wallets | `modules/transfer/service.py`, `modules/ledger/service.py` | `test_transfers_concurrency.py`, `test_migrations_and_audit.py` |
| `FR-TRF-03` | P0 | Deterministic ascending UUID row locking (`order_by(account_id ASC)`) preventing AB-BA deadlocks | `modules/ledger/service.py`, `modules/risk/service.py` | `test_transfers_concurrency.py`, `test_flagship_features.py` |
| `FR-FUND-01` | P0 | Funding intent & `PaymentProviderAdapter` webhook-driven credit without premature posting | `modules/funding/router.py`, `modules/provider_sim/service.py` | `test_funding_withdrawal_webhooks.py`, `test_security_hardening_audit.py` |
| `FR-FUND-02` | P0 | Idempotency replay before daily funding cap & serialized `User FOR NO KEY UPDATE` cap | `modules/funding/router.py` | `test_security_hardening_audit.py` |
| `FR-FUND-03` | P0 | Early destination wallet currency validation on funding & source wallet check on withdrawal | `modules/funding/router.py`, `modules/withdrawal/router.py` | `test_security_hardening_audit.py` |
| `FR-WD-01` | P0 | Available -> Held reservation inside ACID transaction before provider call | `modules/withdrawal/router.py`, `modules/wallet/models.py` | `test_funding_withdrawal_webhooks.py`, `test_transfers_concurrency.py` |
| `FR-WD-02` | P0 | Hold `CAPTURED` or `RELEASED` strictly via validated terminal provider outcome | `modules/provider_sim/service.py`, `modules/reconciliation/service.py` | `test_funding_withdrawal_webhooks.py` |
| `FR-WD-03` | P0 | `UNKNOWN` withdrawal timeout preserves `ACTIVE` hold pending sync/reconciliation | `modules/withdrawal/router.py`, `modules/reconciliation/service.py` | `test_outbox_recon_e2e.py` |
| `FR-PR-01` | P0 | Mutually exclusive `accept` / `decline` / `cancel` via `FOR UPDATE` + `WHERE status='PENDING'` | `modules/payment_request/router.py` | `test_security_hardening_audit.py` |
| `FR-PR-02` | P1 | Single requests, integer-conserving bill splits (`split_group_id`), reminders & tracking | `modules/payment_request/router.py` | `test_merchants_refunds_disputes_recurring.py`, `test_real_wallet_features.py` |
| `FR-MER-01` | P1 | Merchant onboarding, QR invoices, webhook secret rotation, settlement CSV exports & two-step `PaymentIntent` (`HOLD`/`CAPTURE`/`CANCEL`) | `modules/merchant/router.py`, `modules/merchant/payment_intents.py`, `modules/fees/service.py` | `test_merchants_refunds_disputes_recurring.py`, `test_flagship_features.py`, `test_srs_complete_features.py` |
| `FR-FEE-01` | P1 | Versioned `FeePolicy` management with rollback & integer bps fee calculation routed to `SYSTEM_FEE_REVENUE` | `modules/fees/service.py`, `modules/admin/router.py` | `test_srs_complete_features.py` |
| `FR-SUP-01` | P1 | Customer support tickets & internal staff-only notes isolated from customer API views | `modules/support/router.py` | `test_srs_complete_features.py` |
| `FR-REF-01` | P0 | Full & partial compensating refunds (`FOR UPDATE`, remainder check, spent-money `409`) | `modules/refund/service.py` | `test_transfers_concurrency.py`, `test_outbox_recon_e2e.py` |
| `FR-DSP-01` | P1 | Partial-unique open dispute lifecycle & resolution workflows | `modules/dispute/router.py`, `modules/admin/router.py` | `test_merchants_refunds_disputes_recurring.py`, `test_migrations_and_audit.py` |
| `FR-FX-01` | P1 | Expiring FX quotes + dual-currency `FX_SELL`/`FX_BUY` posting batches + liquidity/fee checks | `modules/fx/router.py`, `modules/fx/service.py` | `test_flagship_features.py` |
| `FR-RISK-01` | P0 | Risk policy evaluation (`ALLOW`/`REQUIRE_STEP_UP_AUTH`/`REVIEW`/`REJECT`), KYC tiers & persisted rejections | `modules/risk/service.py` | `test_transfers_concurrency.py`, `test_migrations_and_audit.py`, `test_security_hardening_audit.py` |
| `FR-RISK-02` | P0 | Atomic DB-serialized velocity & daily/monthly usage counters in `Asia/Kolkata` timezone | `modules/risk/service.py`, `modules/limits/models.py` | `test_transfers_concurrency.py`, `test_srs_blueprint.py` |
| `FR-REC-01` | P0 | Keyset-paginated reconciliation, watermark `reconciliation_checkpoints`, severity scoring & assignment | `modules/reconciliation/service.py`, `modules/admin/router.py` | `test_outbox_recon_e2e.py`, `test_security_hardening_audit.py`, `test_srs_complete_features.py` |
| `FR-REC-02` | P0 | Shared `_validate_provider_evidence()` correlation for auto & manual `RECOVER` paths | `modules/reconciliation/service.py` | `test_outbox_recon_e2e.py`, `test_security_hardening_audit.py` |
| `FR-OUT-01` | P0 | Same-transaction outbox insertion (`append_outbox_event`) with `schema_version` & `correlation_id` propagation | `modules/ledger/service.py`, `modules/outbox/worker.py` | `test_outbox_recon_e2e.py`, `test_srs_blueprint.py` |
| `FR-OUT-02` | P1 | Claim/lease (`SKIP LOCKED`) publishing outside DB locks, poison-letter & consumer dedup | `modules/outbox/worker.py` | `test_outbox_recon_e2e.py`, `test_audit_stage2.py`, `integration/test_kafka_broker.py` |
| `FR-NOT-01` | P1 | Persisted DB notifications, channel preferences (`/notifications/preferences`) & post-commit WebSocket notifications (`Sec-WebSocket-Protocol` tickets) | `modules/notification/router.py`, `modules/outbox/worker.py` | `test_audit_stage2.py`, `test_migrations_and_audit.py`, `test_srs_complete_features.py` |
| `FR-ADM-01` | P0 | Admin RBAC (`SUPPORT_AGENT` field minimization, `SUPER_ADMIN` role boundary), `ADMIN_STEP_UP_REQUIRED` & dual-control Maker-Checker (`MANUAL_ADJUSTMENT`, `WALLET_UNFREEZE`, `FEE_POLICY_UPDATE`, `CONFIG_ROLLBACK`) | `modules/admin/router.py`, `modules/audit/service.py` | `test_security_hardening_audit.py`, `test_srs_complete_features.py` |
| `FR-ADM-02` | P0 | Controlled compensating reversals returning `409` on spent funds | `modules/admin/router.py`, `modules/refund/service.py` | `test_outbox_recon_e2e.py` |
| `FR-API-01` | P0 | `/api/v1` versioning, `docs/api/openapi.json`, stable `NexoraError` envelopes, redacted 422 details & `X-Request-ID` | `main.py`, `scripts/export_openapi.py`, `core/exceptions.py`, `core/logging.py` | `test_migrations_and_audit.py`, `test_srs_blueprint.py`, `test_srs_complete_features.py` |
| `FR-API-02` | P0 | Required `Idempotency-Key` across transfers, funding, withdrawals, FX, merchant pay/settle/intents, refunds, PR create/split/accept, reversal | All mutating routers + `modules/idempotency/service.py` | `test_transfers_concurrency.py`, `test_srs_blueprint.py`, `test_srs_complete_features.py` |
| `FR-OPS-01` | P1 | `/health/live`, `/health/ready`, `/health/workers` (`WorkerHeartbeat`), `/admin/workers`, bearer/internal `/metrics`, workers & reconciler CLI | `main.py`, `workers/*`, `core/metrics.py` | `test_security_hardening_audit.py`, `test_srs_complete_features.py`, CLI reconciler |

## 2. Non-Functional Requirements Traceability (`NFR-*`)

| Req ID | Quality Attribute | Verification Evidence |
| --- | --- | --- |
| `NFR-SEC-01` | Security & secrets posture | `Settings._validate_security_posture` (`config.py`), `pip-audit`, `npm audit`, JWT `kid` + rotation (`test_srs_blueprint.py`) |
| `NFR-SEC-02` | DB least privilege & secret column isolation | `core/db_roles.py`, `02-bootstrap-roles.sh`, `test_audit_stage2.py`, `test_srs_blueprint.py` |
| `NFR-REL-01` | Single-TX ACID ledger + projection + outbox | `ledger/service.py` + PostgreSQL deferred triggers (`test_ledger_wallet.py`) |
| `NFR-REL-02` | Canonical hash idempotency & tiered retention | `idempotency/service.py` (`90d` financial / `24h` standard, `test_outbox_recon_e2e.py`) |
| `NFR-CON-01` | Deadlock-free deterministic locking & retry | `wallet_balances` ASC lock + `User -> TransactionLimit` (`test_transfers_concurrency.py`) |
| `NFR-PERF-01` | Measurable read/write baselines & k6 scripts | `scripts/http_benchmark.py`, `infrastructure/k6/load-test.js`, `VERIFICATION_REPORT.md` |
| `NFR-SCAL-01` | Sharded system clearing (`:S0..:S7`) & pool budgets | `ledger/service.py`, `config.py` (`pool_size=8`, `max_overflow=7`), `DEPLOYMENT.md` |
| `NFR-OBS-01` | Template-normalized Prometheus + JSON logs | `core/metrics.py`, `core/logging.py`, `main.py`, Grafana dashboards |
| `NFR-MNT-01` | Modular monolith domain boundaries + ADRs + modular `frontend/src/features/*` | `docs/DECISIONS/ADR-001`..`ADR-012`, `ruff`, `mypy`, `tsc -b` |
| `NFR-PORT-01` | Reproducible containers & lean `.dockerignore` | `backend/.dockerignore`, `frontend/.dockerignore`, `docker-compose*.yml`, CI `containers-smoke` |
| `NFR-ACC-01` | Accessible forms, eye toggle & clear status alerts | `frontend/src/pages/*`, Playwright E2E `payment_workflows.spec.ts` |
| `NFR-UX-01` | Distinct `PENDING`/`UNKNOWN` states & `SIMULATED` badges | `Layout.tsx`, `StatusBadge.tsx`, `FxExchangePage.tsx`, `PaymentsFeaturePages.tsx` |
| `NFR-DR-01` | PITR backup/restore runbook & secret rotation drills | `DISASTER_RECOVERY.md`, `OPERATIONS.md` |
| `NFR-PRIV-01` | Masked lookup, redacted validation errors & restricted views | `user/router.py`, `core/db_roles.py`, `core/logging.py` |
| `NFR-COMP-01` | Honest demo/simulation scope; zero fake compliance claims | Landing/App banner, `API_SPEC.md`, `README.md`, `VERIFICATION_REPORT.md` |

## 3. Current-vs-Target Feature Matrix

| Capability Area | Current Baseline (Simulated Flagship) | Target for Live Regulated Production |
| --- | --- | --- |
| **Ledger & Double-Entry Core** | Full ACID posting batches, immutable entries/headers, ledger-locked projection functions | Same core retained as financial SoR |
| **External Bank / UPI / Card Rails** | `SimulatorProviderAdapter` + signed HMAC simulated webhooks (`LIVE_PROVIDER_CONFIGURED=false` fail-closed outside dev) | Replace simulator with certified PSP / banking adapters behind `PaymentProviderAdapter` |
| **Identity / KYC** | `BASIC`/`VERIFIED`/`FULL` tiers + OTP lockout (`ENABLE_DEV_OTP_ECHO=true` local only) | Integrate verified SMS/email providers + Aadhaar/PAN/KYC & sanctions screening |
| **FX Exchange** | Dual-currency `FX_SELL`/`FX_BUY` postings on curated reference rates with expiring quotes | Connect live FX treasury desk / liquidity quote feed |
| **Deployment & HA** | Single-node Docker Compose dev + hardened Compose prod override | Managed Multi-AZ PostgreSQL (WAL PITR), KMS/Vault secret rotation, external Ingress TLS |
| **Web Client** | React 19 + TypeScript SPA + installable web-shell `manifest.webmanifest` (online-only financial mutations) | Preserve online-only mutation guard; native mobile or audited read-only shell if required |

## 4. Endpoint-to-Idempotency Coverage Matrix

| HTTP Endpoint | Purpose | `Idempotency-Key` Policy | Operation Key & Protection |
| --- | --- | --- | --- |
| `POST /api/v1/transfers` | Peer-to-peer transfer | **Required** | `TRANSFER` (`acquire_idempotency` before balance/limit lock) |
| `POST /api/v1/funding` | Deposit into wallet | **Required** | `FUNDING` (`acquire_idempotency` before KYC daily cap) |
| `POST /api/v1/withdrawals` | Hold + external payout | **Required** | `WITHDRAWAL` |
| `POST /api/v1/fx/convert` | Dual-currency conversion | **Required** | `FX_CONVERT` (pairs with `FOR UPDATE` expiring quote) |
| `POST /api/v1/merchant-payments` | Customer-to-merchant pay | **Required** | `MERCHANT_PAYMENT` |
| `POST /api/v1/merchants/{id}/settlements` | Merchant payout clearing | **Required** | `MERCHANT_SETTLEMENT` |
| `POST /api/v1/refunds` | Partial or full refund | **Required** | `REFUND` |
| `POST /api/v1/payment-requests` | Request funds | **Required** | `PAYMENT_REQUEST_CREATE` |
| `POST /api/v1/payment-requests/split` | Multi-party bill split | **Required** | `BILL_SPLIT_CREATE` |
| `POST /api/v1/payment-requests/{id}/accept` | Fulfill request | **Required** | `PAYMENT_REQUEST_ACCEPT_HTTP` + `PAYMENT_REQUEST_ACCEPT` |
| `POST /api/v1/payment-requests/{id}/decline` | Decline request | **Supported (optional header)** | `PAYMENT_REQUEST_DECLINE` + row-locked conditional `UPDATE` |
| `POST /api/v1/payment-requests/{id}/cancel` | Cancel request | **Supported (optional header)** | `PAYMENT_REQUEST_CANCEL` + row-locked conditional `UPDATE` |
| `POST /api/v1/admin/transactions/{id}/reverse` | Admin reversal / refund | **Required** | `REFUND` / Maker-Checker `admin_approval_requests` |
| `POST /api/v1/webhooks/provider` | Signed external webhook | **Deduplicated by `(provider_name, provider_event_id)`** | Unique PostgreSQL constraint + state-transition guard |
