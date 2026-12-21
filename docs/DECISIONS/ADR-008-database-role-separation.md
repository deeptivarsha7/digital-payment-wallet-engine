# ADR-008: Separation of Migrator, Runtime Application, and Read-Only Database Roles

## Status
Accepted

## Context
Connecting API servers or background workers as the database superuser or table owner negates PostgreSQL trigger and privilege boundaries because table owners can bypass `REVOKE` statements and alter or disable immutability triggers. Similarly, granting unrestricted `SELECT *` to reporting roles exposes password hashes, refresh-token hashes, and encrypted TOTP material.

## Decision
Partition database access into three least-privilege PostgreSQL roles bootstrapped idempotently (`infrastructure/postgres/02-bootstrap-roles.sh` and `core/db_roles.py`):
1. **`nexora_migrator`**: Owns schema objects and executes Alembic DDL migrations exclusively prior to deployment; credentials are injected only into the ephemeral `migrator` job and never into runtime API or worker containers (`DATABASE_SYNC_URL` removed from runtime services).
2. **`nexora_app`**: Runtime API and background worker role (`LOGIN NOINHERIT`); receives `SELECT, INSERT` only on `ledger_entries`, `ledger_posting_batches`, and `audit_logs`, `SELECT, INSERT, UPDATE` only on `ledger_transactions`, `SELECT` only + trusted `EXECUTE` projection functions on `wallet_balances`, and zero privileges on `alembic_version`.
3. **`nexora_readonly`**: Operational reporting/reconciliation inspection role; granted read access to operational and ledger tables while `REVOKE SELECT` + column-level `GRANT SELECT (...)` exclude `password_hash`, `mfa_secret`, `mfa_recovery_hashes`, `transaction_pin_hash`, `email_otp_hash`, `phone_otp_hash`, `reset_token_hash`, and `refresh_token_hash`.

## Consequences
- Application runtime compromise cannot overwrite or erase historical ledger rows, audit trails, or balance projections directly.
- Operational analysts and reconciliation read queries can verify `SUM(DEBIT) == SUM(CREDIT)` without accessing sensitive authentication credentials or session tokens.
