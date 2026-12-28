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

OUTBOX_OLDEST_PENDING_AGE_SECONDS = Gauge(
    "nexora_outbox_oldest_pending_age_seconds",
    "Age in seconds of the oldest pending or retrying outbox event",
)

RECON_OPEN_DISCREPANCIES = Gauge(
    "nexora_reconciliation_open_discrepancies",
    "Current count of unresolved reconciliation discrepancies",
)

RATE_LIMIT_REDIS_DEGRADED_TOTAL = Counter(
    "nexora_rate_limit_redis_degraded_total",
    "Redis rate-limiter fallback or fail-closed trigger events",
    ["fail_closed"],
)

WS_CONNECTIONS_ACTIVE = Gauge(
    "nexora_ws_connections_active",
    "Current active notification WebSocket connections",
)

WS_NOTIFICATIONS_SENT_TOTAL = Counter(
    "nexora_ws_notifications_sent_total",
    "Live notifications pushed over WebSockets",
)

WEBHOOK_EVENTS_TOTAL = Counter(
    "nexora_webhook_events_total",
    "Provider webhook outcomes by processing status and operation type",
    ["status", "operation_type"],
)

WEBHOOK_KEY_SLOT_TOTAL = Counter(
    "nexora_webhook_key_slot_total",
    "Provider webhook signature verifications by secret key slot",
    ["key_slot"],
)

WORKER_HEARTBEAT_TIMESTAMP = Gauge(
    "nexora_worker_heartbeat_unix_seconds",
    "Last recorded Unix timestamp heartbeat per background worker",
    ["worker_name"],
)


def metrics_payload() -> tuple[bytes, str]:
    return generate_latest(), CONTENT_TYPE_LATEST
