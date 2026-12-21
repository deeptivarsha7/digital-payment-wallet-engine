# NexaPay Disaster Recovery & Data Integrity Guide

## 1. PostgreSQL Backup & Point-in-Time Recovery (PITR)
- PostgreSQL 18 holds **100% of authoritative financial state** (`ledger_transactions`, `ledger_posting_batches`, `ledger_entries`, `wallet_balances`, `idempotency_records`, `outbox_events`, `scheduled_jobs`).
- Enable continuous WAL archiving (`archive_mode = on`) paired with scheduled `pg_basebackup` snapshots.
- After any point-in-time restore, always run strictly read-only verification before re-opening traffic:
  ```bash
  python -m nexora.workers.reconciler --once --strict --full-history
  ```

## 2. Secret & MFA Key Rotation / Recovery
1. Keep encrypted backups of `MFA_ENCRYPTION_KEY`, `JWT_SECRET_KEY`, and `PROVIDER_WEBHOOK_SECRET` in your external secret manager (never inside the database or repository).
2. Zero-downtime JWT rotation: set `JWT_PREVIOUS_SECRET_KEY=<old_key>`, `JWT_SECRET_KEY=<new_key>`, and increment `JWT_KEY_ID` during the access-token overlap window.
3. Zero-downtime MFA key rotation:
   - Set `MFA_PREVIOUS_ENCRYPTION_KEY=<old_key>` and `MFA_ENCRYPTION_KEY=<new_key>`.
   - Users authenticating via TOTP (`/auth/login`, `/auth/step-up`, `/auth/mfa/enable`) transparently re-encrypt stored `enc:v1:...` ciphertexts under `<new_key>` in `user_credentials.mfa_secret`.
4. Schema downgrade safety: migration `0004_security_invariants` intentionally preserves `mfa_secret` width (`VARCHAR(256)`) on downgrade so encrypted secrets are never truncated.
5. Zero-downtime webhook secret rotation: set `PROVIDER_WEBHOOK_PREVIOUS_SECRET=<old_secret>` and `PROVIDER_WEBHOOK_SECRET=<new_secret>` during gateway rollover.
