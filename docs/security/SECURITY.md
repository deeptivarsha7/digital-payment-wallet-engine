# NexaPay (Nexora Engine) — Security & Threat Model Controls

## Security Controls Implemented
- **Password Hashing**: Argon2id (`time_cost=2`, `memory_cost=65536`, `parallelism=2`).
- **Browser Credential & Session Security**: Short-lived 15-minute JWT access tokens retained solely in frontend memory (zero `localStorage` tokens); 14-day opaque refresh tokens delivered strictly via `HttpOnly`, `SameSite=Lax` (`Secure` in production) cookies + double-submit `X-CSRF-Token` validation and stored as SHA-256 hashes in `user_sessions`. `/auth/refresh` acquires `SELECT ... FOR UPDATE` on `user_sessions` so concurrent tabs serialize rotation, and reuse of any already-rotated token revokes the entire `token_family_id`.
- **Session-Bound Step-Up & WebSocket Tickets**: Step-up tokens (`X-Step-Up-Token`) bind both `sub` (`user_id`) and `sid` (`session_id`) so step-up auth cannot be replayed across sessions. Live WebSockets authenticate via 30-second single-use opaque tickets (`POST /auth/ws-ticket`), verify browser `Origin`, confirm active non-revoked DB session state, and cap concurrent sockets per user.
- **Fail-Closed Production Posture**: Production startup rejects default/placeholder secrets, `debug=True`, `enable_dev_otp_echo=True`, keys < 32 bytes, or identical JWT/webhook signing secrets.
- **MFA & Lockout**: Optional pyotp TOTP MFA (`mfa_enabled`) + automatic account lockout after 5 failed login attempts.
- **Authorization (RBAC + Ownership)**: Every customer endpoint validates `wallet.user_id == auth.user.id` or party membership on transactions; `/api/v1/admin/*` enforces explicit roles (`SUPPORT_AGENT`, `FINANCE_OPERATOR`, `ADMIN`, `SUPER_ADMIN`).
- **Webhook Integrity & Secret Rotation**: Incoming provider webhooks require `X-Nexora-Timestamp` within 300s replay window, constant-time `HMAC-SHA256` signature check (supporting zero-downtime `provider_webhook_previous_secret` rotation), `operation_type` / `amount_minor` / `currency` validation, `delivery_attempts` audit logging, and deduplication by `provider_event_id`.
- **Database & HTTP Hardening**: `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Cache-Control: no-store` on `/api/v1/*`, 2 MiB body size cap, Redis/in-memory rate limiting, structured JSON log redaction, and `BEFORE UPDATE OR DELETE OR TRUNCATE` triggers + `PUBLIC` DDL revocations on `ledger_entries` & `audit_logs`.

## Transaction State Machine
- `CREATED -> PENDING | PROCESSING | SUCCEEDED | FAILED | CANCELLED`
- `PENDING -> REQUIRES_ACTION | PROCESSING | SUCCEEDED | FAILED | CANCELLED | EXPIRED | UNKNOWN`
- `UNKNOWN -> SUCCEEDED | FAILED | REVERSED` (via signed webhook or controlled Reconciliation recovery)
- `SUCCEEDED -> PARTIALLY_REFUNDED | REFUNDED | REVERSED | DISPUTED`
- Terminal states (`FAILED`, `CANCELLED`, `EXPIRED`, `REVERSED`, `REFUNDED`) reject all further transitions.
