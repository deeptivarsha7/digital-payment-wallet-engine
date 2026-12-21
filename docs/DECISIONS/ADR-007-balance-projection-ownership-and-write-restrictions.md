# ADR-007: Balance Projection Ownership and Restricted Write Path

## Status
Accepted

## Context
`wallet_balances` serves as a high-speed read projection keyed by `(account_id)` alongside the append-only double-entry `ledger_entries` table. If the application role can issue arbitrary direct `UPDATE wallet_balances` statements, an application bug or direct DML mistake could cause available/held balances to diverge from authoritative ledger history.

## Decision
- Revoke direct `INSERT`, `UPDATE`, `DELETE`, and `TRUNCATE` privileges on `wallet_balances` from `nexora_app` and `PUBLIC` (`core/db_roles.py` and migration `0009_projection_write_guard`).
- Expose exactly two `SECURITY DEFINER` PostgreSQL functions (`SET search_path = public, pg_temp`), executable by `nexora_app`:
  1. `fn_init_wallet_balance_projection(account_id, wallet_id, currency)` — initializes new account rows strictly with `balance_minor = 0, version = 1`.
  2. `fn_apply_wallet_balance_projection(account_id, expected_version, new_balance_minor, updated_at)` — updates optimistic versioned balance projections only under trusted ledger posting execution (`nexora.allow_projection_write = '1'`).
- Enforce three PostgreSQL trigger layers on `wallet_balances`:
  - `trg_protect_wallet_balances_projection` (`BEFORE INSERT OR UPDATE OR DELETE`): rejects direct writes bypassing the trusted projection functions.
  - `trg_no_truncate_wallet_balances` (`BEFORE TRUNCATE`): prevents destructive table truncation.
  - `trg_verify_wb_matches_ledger` (`DEFERRABLE INITIALLY DEFERRED AFTER INSERT OR UPDATE`): proves at commit time that every written `wallet_balances.balance_minor` equals the exact ledger-derived balance computed from `ledger_entries` according to `ledger_accounts.normal_balance`.

## Consequences
- Direct SQL or ORM updates to `wallet_balances` fail immediately, both at the `nexora_app` privilege layer and trigger layer.
- Even calls to `fn_apply_wallet_balance_projection` cannot commit unless corresponding balanced double-entry rows exist in `ledger_entries`, keeping the ledger 100% authoritative at commit time.
