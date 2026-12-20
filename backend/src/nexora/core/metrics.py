from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest

HTTP_REQUESTS_TOTAL = Counter(
    "nexora_http_requests_total",
    "Total HTTP requests handled by Nexora Wallet API",
    ["method", "path", "status"],
)

HTTP_REQUEST_DURATION_SECONDS = Histogram(
    "nexora_http_request_duration_seconds",
    "HTTP request latency in seconds",
    ["method", "path"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0),
)

TRANSACTIONS_TOTAL = Counter(
    "nexora_transactions_total",
    "Financial transactions processed by type and status",
    ["tx_type", "status", "currency"],
)

IDEMPOTENCY_HITS_TOTAL = Counter(
    "nexora_idempotency_hits_total",
    "Idempotent replay hits preventing duplicate financial execution",
    ["operation"],
)

RISK_DECISIONS_TOTAL = Counter(
    "nexora_risk_decisions_total",
    "Risk engine evaluations by decision",
    ["decision", "operation"],
)

OUTBOX_PENDING_EVENTS = Gauge(
    "nexora_outbox_pending_events",
    "Current count of unpublished outbox events",
)

OUTBOX_POISON_EVENTS = Gauge(
    "nexora_outbox_poison_events",
    "Current count of dead-letter poison outbox events",
)

RECON_OPEN_DISCREPANCIES = Gauge(
    "nexora_reconciliation_open_discrepancies",
    "Current count of unresolved reconciliation discrepancies",
)


def metrics_payload() -> tuple[bytes, str]:
    return generate_latest(), CONTENT_TYPE_LATEST
