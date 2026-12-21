# NexaPay Deployment Guide

## 1. Environment Preparation
```bash
cp .env.example .env
```
Generate three independent 256-bit random secrets (`>= 32` chars each; never reuse secrets across JWT, webhooks, and MFA):
```bash
python -c "import secrets; [print(secrets.token_hex(32)) for _ in range(3)]"
```
Populate `.env`:
- `JWT_SECRET_KEY`
- `PROVIDER_WEBHOOK_SECRET`
- `MFA_ENCRYPTION_KEY`
- Distinct PostgreSQL credentials (`POSTGRES_PASSWORD`, `POSTGRES_MIGRATOR_PASSWORD`, `POSTGRES_APP_PASSWORD`, `POSTGRES_READONLY_PASSWORD`) and `REDIS_PASSWORD`.

## 2. Local Development / Demo Stack
Base `docker-compose.yml` runs a local development topology (Postgres 18, single-node Redis with password, single-node Kafka, dedicated `migrator`, `backend`, workers, Prometheus, Grafana):
```bash
docker compose up --build
```
Web UI: `http://localhost:5173` · OpenAPI: `http://localhost:8000/docs` · Prometheus: `http://localhost:9090` · Grafana: `http://localhost:3000`.

## 3. Hardened Production-Style Compose Override
`docker-compose.prod.yml` enforces:
- `APP_ENV=production`, `DEBUG=false`, `ENABLE_DEV_OTP_ECHO=false`, `COOKIE_SECURE=true`, `RATE_LIMIT_FAIL_CLOSED_AUTH=true`.
- Mandatory non-placeholder secrets (`JWT_SECRET_KEY`, `PROVIDER_WEBHOOK_SECRET`, independent `MFA_ENCRYPTION_KEY`, `CORS_ORIGINS`).
- Least-privilege runtime PostgreSQL role `nexora_app` (lacking `UPDATE`/`DELETE`/`TRUNCATE` on `ledger_entries`, `ledger_posting_batches`, `audit_logs`).
- Public host port bindings removed (`ports: !override []`) from `postgres`, `redis`, `kafka`, and `backend` so external traffic enters solely through a reverse proxy / TLS termination tier.

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
```

## 4. PostgreSQL Connection-Pool Capacity Budgeting
Every API worker process and each background worker (`outbox`, `notification`, `scheduled_jobs`, `recurring`, `reconciler`) opens an independent SQLAlchemy pool sized `db_pool_size + db_max_overflow` (default `8 + 7 = 15` connections per process).

Always validate prior to scaling workers or uvicorn processes:
$$\text{Total Max Connections} = (N_{\text{API workers}} + N_{\text{background workers}}) \times (\text{db\_pool\_size} + \text{db\_max\_overflow}) + N_{\text{maintenance}} < \text{max\_connections}_{\text{Postgres}}$$

- With default `max_connections = 100` and default pool settings (`15` per process), reserve `10` connections for `alembic` migrations/psql monitoring (`15 * 6 + 10 = 100`).
- Exceeding this formula requires increasing `max_connections` (e.g., `200` in Compose) or lowering per-process `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` and introducing PgBouncer in transaction/session-compatible mode (`statement_cache_size=0` if transaction pooled; note session-local PG settings remain compatible cleanly with session pooling or direct connections).
