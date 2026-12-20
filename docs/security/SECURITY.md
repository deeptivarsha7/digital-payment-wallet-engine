# Nexora Wallet — Security & Payment Workflows

## Security Controls Implemented
- **Password Hashing**: Argon2id (`time_cost=2`, `memory_cost=65536`, `parallelism=2`).
- **Token & Session Security**: 15-minute signed JWT access tokens + 14-day rotating opaque refresh tokens stored as SHA-256 hashes in `user_sessions`. Reuse of an already rotated refresh token revokes the entire `token_family_id`.
- **MFA & Lockout**: Optional pyotp TOTP MFA (`mfa_enabled`) + automatic account lockout after 5 failed login attempts.
- **Authorization (RBAC + Ownership)**: Every customer endpoint validates `wallet.user_id == auth.user.id` or party membership on transactions; `/api/v1/admin/*` enforces explicit roles (`SUPPORT_AGENT`, `FINANCE_OPERATOR`, `ADMIN`, `SUPER_ADMIN`).
- **Webhook Integrity**: Incoming provider webhooks require `X-Nexora-Timestamp` within 300s replay window and valid HMAC-SHA256 `X-Nexora-Signature`, verified in constant time (`hmac.compare_digest`), and deduplicated by `provider_event_id`.
- **HTTP Hardening**: `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Cache-Control: no-store` on `/api/v1/*`, 2 MiB body size cap, Redis/in-memory rate limiting, and structured JSON log redaction.

## Transaction State Machine
- `CREATED -> PENDING | PROCESSING | SUCCEEDED | FAILED | CANCELLED`
- `PENDING -> REQUIRES_ACTION | PROCESSING | SUCCEEDED | FAILED | CANCELLED | EXPIRED | UNKNOWN`
- `UNKNOWN -> SUCCEEDED | FAILED | REVERSED` (via signed webhook or controlled Reconciliation recovery)
- `SUCCEEDED -> PARTIALLY_REFUNDED | REFUNDED | REVERSED | DISPUTED`
- Terminal states (`FAILED`, `CANCELLED`, `EXPIRED`, `REVERSED`, `REFUNDED`) reject all further transitions.
