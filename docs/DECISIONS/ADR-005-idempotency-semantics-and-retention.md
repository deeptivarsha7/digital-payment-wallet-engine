# ADR-005: Durable Atomic Idempotency Semantics and Risk-Tiered Retention

## Status
Accepted

## Context
Network timeouts, reverse-proxy retries, mobile/browser reloads, and duplicate client submissions can replay mutating payment requests after the server has already committed a financial side effect. Conversely, retrying an operation with the same key but a altered amount or recipient indicates client corruption or tampering.

## Decision
- Every retriable financial mutation (`POST /transfers`, `/funding`, `/withdrawals`, `/fx/convert`, `/merchant-payments`, `/merchants/{id}/settlements`, `/refunds`, `/payment-requests`, `/payment-requests/split`, `/payment-requests/{id}/accept`, `/admin/transactions/{id}/reverse`) requires an `Idempotency-Key` header; payment-request `/decline` and `/cancel` also support replay-before-state-check when an `Idempotency-Key` is provided.
- `acquire_idempotency()` runs atomically via `INSERT INTO idempotency_records ... ON CONFLICT DO NOTHING` + canonical SHA-256 `request_hash` verification **before** business state checks or spending-limit consumption.
- Mismatched canonical payloads with the same key fail deterministically with `HTTP 422 (IDEMPOTENCY_PAYLOAD_MISMATCH)`.
- `IN_PROGRESS` financial records never expire silently; completed `FINANCIAL` keys default to **90 days** retention (`financial_idempotency_retention_days`) while `STANDARD` non-financial keys expire after **24 hours** (`standard_idempotency_retention_hours`).
- Frontend flows persist active idempotency keys in `sessionStorage` (`frontend/src/utils/idempotency.ts`) across reloads until terminal completion.

## Consequences
- Identical retries across network drops or page reloads return the originally committed response with `idempotent_replay: true` and zero extra ledger entries.
- Payment-request acceptance and funding retries replay stored responses cleanly even after request status changes or daily caps are reached by the original call.
