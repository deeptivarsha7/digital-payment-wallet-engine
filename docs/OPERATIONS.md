# NexaPay Operations Runbook

## 1. Service & Worker Topology
NexaPay separates HTTP request handling from background processing across distinct entrypoints sharing PostgreSQL 18 as the authoritative financial source of truth:

| Process | Entrypoint | Responsibility |
| --- | --- | --- |
| **API Server** | `uvicorn nexora.main:app` (`ENABLE_BACKGROUND_WORKERS=false`) | HTTP/WebSocket API + Redis WS Pub/Sub relay |
| **Schema Migrator** | `alembic upgrade head` (connecting as `nexora` / `nexora_migrator`) | Schema migrations prior to rollout |
| **Outbox Dispatcher** | `python -m nexora.workers.outbox_worker` | `FOR UPDATE SKIP LOCKED` lease claim -> outside-TX Kafka publish |
| **Notification Consumer** | `python -m nexora.workers.notification_worker` | Supervised Kafka consumer -> idempotent DB notifications + Redis relay |
| **Scheduled Jobs Worker** | `python -m nexora.workers.scheduled_jobs_worker` | Claims durable PostgreSQL `scheduled_jobs` for delayed webhooks |
| **Recurring Payments Worker** | `python -m nexora.workers.recurring_worker` | Executes due schedules with `SAVEPOINT` isolation |
| **Reconciliation Worker** | `python -m nexora.workers.reconciler [--window-hours 24]` | Incremental/full reconciliation, `UNKNOWN` recovery, idempotency expiry |

> **Configuration Rule**: Never run the reconciler with `--flush-outbox` under mismatched `KAFKA_ENABLED` settings compared to `outbox_worker`. Keep `outbox-worker` as the canonical broker publisher.

## 2. Outbox Dead-Letter Poison Inspection & Replay
1. Inspect dead-letter events (`retry_count >= outbox_max_retries`):
   `GET /api/v1/admin/outbox/poison`
2. Diagnose and resolve the downstream outage or payload issue.
3. Replay an individual event cleanly:
   `POST /api/v1/admin/outbox/{event_id}/replay`

## 3. Reconciliation Modes
- **Incremental (default scheduled window)**: `python -m nexora.workers.reconciler --once --strict --window-hours 24`
- **Full historical ledger & settlement audit**: `python -m nexora.workers.reconciler --once --strict --full-history`
- **Exit Code `2`**: Returned in `--strict` mode whenever open discrepancies or ledger integrity errors exist.

## 4. Database Verification Queries
Connect as `nexora_readonly` for operational queries (`SELECT` only, zero mutation privilege, zero access to credential/session hashes):
```sql
SELECT currency, SUM(CASE WHEN entry_type='DEBIT' THEN amount_minor ELSE -amount_minor END) AS net_zero_delta
FROM ledger_entries GROUP BY currency;
```

## 5. Incident Response & Alerting Runbook

1. **Outbox Lag / Poison Surge (`OUTBOX_POISON_EVENTS > 0` or rising oldest pending age)**:
   - Inspect `/ready` (`kafka_enabled`, `redis`, `database`) and broker connectivity.
   - Review poison rows via `GET /api/v1/admin/outbox/poison`, resolve root cause, and replay via `POST /api/v1/admin/outbox/{event_id}/replay`.
2. **Reconciliation Discrepancy / Exit Code `2`**:
   - Freeze impacted accounts if suspicious (`POST /api/v1/admin/wallets/{wallet_id}/status` with `frozen_by=ADMIN`).
   - Run `python -m nexora.workers.reconciler --once --strict --full-history` against a read snapshot to classify `MISSING_INTERNAL`, `AMOUNT_MISMATCH`, or `PROJECTION_DRIFT`.
   - Resolve via Maker-Checker / `POST /api/v1/admin/reconciliation/discrepancies/{id}/resolve` with verified provider evidence (`external_reference`, `amount_minor`, `currency`, terminal status) or controlled compensating entry.
3. **Database Lock Contention (`503 RETRYABLE_DB_CONTENTION` spike)**:
   - Check `pg_stat_activity` for long-running queries hitting `lock_timeout` (3s) / `statement_timeout` (15s) / `idle_in_transaction_session_timeout` (10s).
   - Terminate offending idle sessions cleanly; hot-account clearing buckets (`:S0..:S7`) prevent global contra serialization.

## 6. Zero-Downtime Secret & Key Rotation Runbook

- **JWT Signing Key Rotation (`kid`)**:
  1. Keep current key in `JWT_PREVIOUS_SECRET_KEY`.
  2. Set new `JWT_SECRET_KEY` (>= 32 chars) and increment `JWT_KEY_ID` (e.g., `k1` -> `k2`).
  3. Deploy API rollout. New access tokens carry `"kid": "k2"` while tokens signed with `k1` validate seamlessly during the 15-minute access TTL window.
  4. Once `access_token_expire_minutes` elapses, unset `JWT_PREVIOUS_SECRET_KEY` and redeploy.
- **MFA TOTP Encryption Key Rotation**:
  1. Set `MFA_PREVIOUS_ENCRYPTION_KEY=<old_key>` and `MFA_ENCRYPTION_KEY=<new_key>` (independent from JWT/webhook secrets).
  2. Active users transparently re-encrypt `enc:v1:...` ciphertexts on their next TOTP login/step-up/enable, or run an offline migrator-supervised batch re-encryption pass before removing `MFA_PREVIOUS_ENCRYPTION_KEY`.
- **Provider Webhook HMAC Secret Rotation**:
  1. Set `PROVIDER_WEBHOOK_PREVIOUS_SECRET=<old_secret>` and `PROVIDER_WEBHOOK_SECRET=<new_secret>`.
  2. Switch the external provider's signing key.
  3. After all in-flight callbacks inside `WEBHOOK_REPLAY_WINDOW_SECONDS` complete, unset `PROVIDER_WEBHOOK_PREVIOUS_SECRET`.
