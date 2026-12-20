# ADR-003: Transactional Outbox Claim/Lease & Durable Scheduled Provider Jobs

## Status
Accepted

## Context
Holding PostgreSQL row locks across Kafka network I/O causes connection-pool starvation under broker lag, while `asyncio.create_task()` background tasks lose delayed provider webhooks on process restarts.

## Decision
1. `outbox_worker` runs a three-phase claim (`FOR UPDATE SKIP LOCKED` + lease) -> broker publish outside DB locks -> finalize/backoff/poison flow, paired with idempotent PostgreSQL deduplication (`processed_events`) and post-commit WebSocket dispatch (`after_commit` + Redis Pub/Sub).
2. Delayed provider settlements enqueue into durable PostgreSQL `scheduled_jobs` inside the initiating transaction and execute asynchronously via `scheduled_jobs_worker` using the same claim/lease protocol.
3. All worker processes (`api`, `outbox-worker`, `notification-worker`, `provider-jobs-worker`, `recurring-worker`, `reconciler`) share unified broker environment configuration.
