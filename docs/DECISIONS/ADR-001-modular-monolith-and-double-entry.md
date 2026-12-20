# ADR-001: Modular Monolith with PostgreSQL Double-Entry Source of Truth

## Status
Accepted

## Context
Financial mutations (transfers, multi-phase withdrawal holds/captures/releases, refunds, settlements) require strict multi-account ACID atomicity. Distributing transfers across microservices introduces two-phase commit hazards and partial failure windows.

## Decision
Implement Nexora as a FastAPI modular monolith backed by **PostgreSQL 18** as the single authoritative system of record for balances, double-entry ledger entries, posting batches, idempotency, and outbox/scheduled jobs, while delegating coordination/streaming strictly as non-authoritative infrastructure (`Redis`, `Apache Kafka`).

## Consequences
- Every transfer and settlement executes inside a single PostgreSQL `READ COMMITTED` transaction guarded by deterministic row locks and deferred commit triggers.
- Domain modules (`auth`, `wallet`, `ledger`, `transfer`, `funding`, `withdrawal`, `merchant`, `refund`, `dispute`, `risk`, `reconciliation`, `outbox`, `audit`, `admin`) remain isolated for testing and future selective extraction.
