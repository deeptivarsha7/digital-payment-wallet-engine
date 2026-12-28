# ADR-012: Horizontal Evolution — Hot-Account Sharding, Partitioning, and Outbox Saga Orchestration

## Status
Accepted

## Context
A modular monolith backed by a single primary PostgreSQL database gives NexaPay atomic ACID double-entry transactions, simple operational debugging, and zero distributed two-phase commit overhead at capstone and early-production scale. However, sustained growth introduces three classic scaling pressure points: lock contention on singleton treasury/clearing accounts, unbounded table growth on append-only audit/ledger tables, and multi-domain settlement workflows spanning external banking partners.

## Decision
1. **Hash-Sharded System Clearing Accounts Already Enforced (`SYSTEM_*:S0..S7`)**:
   - High-traffic singleton clearing accounts (`SYSTEM_SETTLEMENT_CLEARING`, `SYSTEM_FX_LIQUIDITY`, `SYSTEM_FEE_REVENUE`, `SYSTEM_EXTERNAL_FUNDING`, `SYSTEM_EXTERNAL_WITHDRAWAL`) are pre-sharded into `8` deterministic buckets keyed by `UUID % 8` (`ensure_system_accounts(..., shard_key=...)`).
   - Reconciler summation (`SUM(DEBIT) == SUM(CREDIT)`) aggregates transparently across all shards of a currency, eliminating single-row hotspot bottlenecks without breaking accounting conservation.
2. **Time-Range Partitioning Path for Append-Only Tables**:
   - `ledger_entries`, `ledger_posting_batches`, and `audit_logs` carry immutable `created_at` timestamps and append-only triggers, enabling seamless migration to monthly PostgreSQL declarative range partitions (`PARTITION BY RANGE (created_at)`) with zero application query changes.
3. **Read-Replica & Least-Privilege Separation (`nexora_readonly`)**:
   - Heavy statement exports, analytics aggregation, and historical reporting can be routed to an asynchronous PostgreSQL read replica using the existing column-restricted `nexora_readonly` role while authoritative transfers stay strictly on the primary RW pool.
4. **Outbox-Driven Choreography / Saga Evolution**:
   - Because all committed financial mutations emit schema-versioned (`event_version`) transactional `outbox_events` with `correlation_id`, `occurred_at`, and `aggregate_id`, future service extraction (e.g., splitting Payout Rails, Fraud Scoring, or FX Liquidity into dedicated services) converts direct module calls into durable Kafka-backed Saga steps without sacrificing at-least-once delivery or idempotent deduplication (`processed_events`).

## Consequences
- **Positive**: Clean upgrade path from single-node PostgreSQL modular monolith to high-throughput partitioned storage and domain Sagas without premature microservices complexity.
- **Trade-Off**: Shard counts (`S0..S7`) and outbox schema versions must remain backward-compatible during rolling upgrades.
