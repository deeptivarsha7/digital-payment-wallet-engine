# NexaPay (Nexora Engine) — Security & Threat Model Controls

## Security Controls Implemented
- **Password Hashing**: Argon2id (`time_cost=2`, `memory_cost=65536`, `parallelism=2`).
- **Browser Credential & Session Security**: Short-lived 15-minute JWT access tokens retained solely in frontend memory (zero `localStorage` tokens); 14-day opaque refresh tokens delivered strictly via `HttpOnly`, `SameSite=Lax` (`Secure` in production) cookies + double-submit `X-CSRF-Token` validation and stored as SHA-256 hashes in `user_sessions`. `/auth/refresh` acquires `SELECT ... FOR UPDATE` on `user_sessions` so concurrent tabs serialize rotation, and reuse of any already-rotated token revokes the entire `token_family_id`.
- **Session-Bound Step-Up & WebSocket Tickets**: Step-up tokens (`X-Step-Up-Token`) bind both `sub` (`user_id`) and `sid` (`session_id`) so step-up auth cannot be replayed across sessions. Live WebSockets authenticate via 30-second single-use opaque tickets (`POST /auth/ws-ticket`), verify browser `Origin`, confirm active non-revoked DB session state, and cap concurrent sockets per user.
- **Fail-Closed Production Posture**: Production startup rejects default/placeholder secrets, `debug=True`, `enable_dev_otp_echo=True`, keys < 32 bytes, or identical JWT/webhook signing secrets.
- **MFA Encryption, No Step-Up Bypass & Lockout**: TOTP MFA secrets are encrypted at rest via `Fernet`/`MultiFernet` (`enc:v1:...`, key-rotation ready with `MFA_PREVIOUS_ENCRYPTION_KEY`) in a 256-char `mfa_secret` column. When `mfa_enabled=True`, `/auth/step-up` strictly requires TOTP (password-only step-up is rejected with `401 MFA_REQUIRED_FOR_STEP_UP`). `/auth/change-password` revokes all other active sessions, unknown logins execute constant-work dummy Argon2id verification, `/verify-otp` / `/resend-otp` / `/password-reset/*` enforce atomic Redis Lua sliding-window throttling, and 5 failed logins trigger temporary lockout.
- **Database, HTTP & Log Hardening**: `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Cache-Control: no-store` on `/api/v1/*`, streaming 2 MiB body cap (`413`), malformed `Content-Length` rejection (`400`), sanitized 422 validation errors (no echoed password/secret `input`), structured JSON log filter redacting query `ticket`/`token` params, route-template Prometheus metrics (preventing label cardinality DoS), and `BEFORE UPDATE OR DELETE OR TRUNCATE` triggers + `PUBLIC` DDL revocations on `ledger_entries` & `audit_logs`. See [Threat Model](file:///d:/DEEPTI/Projects/payment_system/docs/THREAT_MODEL.md).

## Transaction State Machine
- `CREATED -> PENDING | PROCESSING | SUCCEEDED | FAILED | CANCELLED`
- `PENDING -> REQUIRES_ACTION | PROCESSING | SUCCEEDED | FAILED | CANCELLED | EXPIRED | UNKNOWN`
- `UNKNOWN -> SUCCEEDED | FAILED | REVERSED` (via signed webhook or controlled Reconciliation recovery)
- `SUCCEEDED -> PARTIALLY_REFUNDED | REFUNDED | REVERSED | DISPUTED`
- Terminal states (`FAILED`, `CANCELLED`, `EXPIRED`, `REVERSED`, `REFUNDED`) reject all further transitions.
