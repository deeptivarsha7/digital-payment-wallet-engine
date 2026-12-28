# ADR-009: Session-Bound Refresh Cookies, Double-Submit CSRF, and Encrypted MFA Secrets

## Status
Accepted

## Context
Digital wallet frontends traditionally stored both short-lived access JWTs and long-lived refresh tokens in `localStorage`, exposing refresh credentials to any reflected or third-party XSS payload. Separately, TOTP MFA secrets stored as plaintext strings or shared globally across sessions create hijack risk if an attacker briefly obtains read access to a session or database snapshot, and passing bearer JWTs in WebSocket query strings exposes credentials in proxy access logs.

## Decision
1. **Memory-Only Access Tokens + HttpOnly Refresh Cookies**: The browser SPA holds short-lived access tokens strictly in JavaScript module memory (`inMemoryAccessToken`) and receives rotating opaque refresh tokens exclusively inside an `HttpOnly`, `SameSite`, `Secure` (in non-dev) cookie.
2. **Double-Submit CSRF Protection**: Refresh and logout cookie-authenticated routes require a matching double-submit `X-CSRF-Token` header paired with the `nexora_csrf` cookie.
3. **Refresh-Rotation Reuse Detection & Session Binding**: `/auth/refresh` locks the token row (`SELECT ... FOR UPDATE`), revokes the entire `token_family_id` on token replay, and binds `X-Step-Up-Token` challenges to the exact active `session_id` (`sid` claim).
4. **Encrypted MFA Secrets & Anti-Replay**: TOTP secrets (`user_credentials.mfa_secret_encrypted`) are encrypted at rest with a dedicated Fernet-derived key (`MFA_ENCRYPTION_KEY`), protected by OTP/TOTP failure lockout counters, and paired with one-time hashed recovery codes.
5. **Single-Use Ephemeral WebSocket Tickets**: Clients exchange an authenticated API call (`POST /auth/ws-ticket`) for a single-use Redis-backed ticket transmitted via the `Sec-WebSocket-Protocol` (`nexora.ticket.<token>`) subprotocol header instead of URL query strings.

## Consequences
- **Positive**: XSS scripts cannot exfiltrate refresh credentials via `localStorage`; stolen refresh tokens trigger family-wide revocation; WebSocket URLs remain credential-free in reverse-proxy logs.
- **Trade-Off**: Page reloads perform one silent `/auth/refresh` round-trip serialized via `navigator.locks` in the SPA, and cross-origin embedding requires aligned CORS + cookie policies.
