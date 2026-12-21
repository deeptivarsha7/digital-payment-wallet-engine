from functools import lru_cache

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_PLACEHOLDER_SECRET_MARKERS = ("dev-only-", "change-me-", "local-testing", "example")


class Settings(BaseSettings):
    """Application settings loaded from environment variables and .env files."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "NexaPay"
    app_env: str = "development"
    debug: bool = False
    api_v1_prefix: str = "/api/v1"

    # Database
    database_url: str = "postgresql+asyncpg://nexora:nexora_dev_pass@localhost:5432/nexora_wallet"
    database_sync_url: str = "postgresql+psycopg://nexora:nexora_dev_pass@localhost:5432/nexora_wallet"
    db_pool_size: int = 8
    db_max_overflow: int = 7
    db_lock_timeout_ms: int = 3000
    db_statement_timeout_ms: int = 15000
    db_idle_in_transaction_timeout_ms: int = 10000
    db_echo: bool = False

    # Redis
    redis_enabled: bool = False
    redis_url: str = "redis://localhost:6379/0"

    # Kafka
    kafka_enabled: bool = False
    kafka_bootstrap_servers: str = "localhost:9092"
    kafka_topic_prefix: str = "nexora.events"

    # Security / Auth
    jwt_secret_key: str = "dev-only-change-this-256-bit-nexora-secret-key-for-local-testing-2026"
    jwt_previous_secret_key: str | None = None
    jwt_key_id: str = "k1"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 15
    refresh_token_expire_days: int = 14
    step_up_token_expire_minutes: int = 5
    max_login_attempts: int = 5
    lockout_minutes: int = 15
    enable_dev_otp_echo: bool = False
    cookie_secure: bool = False
    mfa_encryption_key: str | None = None
    mfa_previous_encryption_key: str | None = None

    # Idempotency Retention
    financial_idempotency_retention_days: int = 90
    standard_idempotency_retention_hours: int = 24

    # Provider webhook & simulator
    enable_provider_simulator: bool | None = None
    live_provider_configured: bool = False
    provider_webhook_secret: str = "dev-only-provider-webhook-hmac-secret-2026"
    provider_webhook_previous_secret: str | None = None
    provider_simulator_latency_ms: int = 10
    webhook_replay_window_seconds: int = 300
    max_funding_per_tx_minor: int = 100_000_000
    require_verified_contact_for_payouts: bool = False
    limit_timezone: str = "Asia/Kolkata"

    # Rate limits, proxies, & observability
    cors_origins: list[str] = Field(
        default_factory=lambda: [
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:5174",
            "http://127.0.0.1:5174",
            "http://localhost:3000",
        ]
    )
    trusted_proxy_cidrs: list[str] = Field(
        default_factory=lambda: [
            "127.0.0.1/32",
            "::1/128",
            "10.0.0.0/8",
            "172.16.0.0/12",
            "192.168.0.0/16",
        ]
    )
    metrics_token: str | None = None
    rate_limit_per_minute: int = 240
    auth_rate_limit_per_minute: int = 40
    rate_limit_fail_closed_auth: bool = True
    max_request_body_bytes: int = 2 * 1024 * 1024  # 2 MiB
    ws_ticket_ttl_seconds: int = 30
    ws_max_connections_per_user: int = 5
    ws_idle_timeout_seconds: int = 120
    ws_max_message_bytes: int = 4096

    # Workers & Reconciliation
    outbox_poll_interval_seconds: float = 0.75
    outbox_max_retries: int = 5
    outbox_lease_seconds: int = 30
    recurring_poll_interval_seconds: float = 15.0
    scheduled_jobs_poll_interval_seconds: float = 1.0
    reconciliation_window_hours: int | None = 24
    enable_background_workers: bool = True

    @property
    def is_dev_or_test(self) -> bool:
        return self.app_env.strip().lower() in {"development", "dev", "local", "test"}

    @property
    def is_non_dev(self) -> bool:
        return not self.is_dev_or_test

    @property
    def is_provider_simulator_enabled(self) -> bool:
        if self.is_non_dev:
            return False
        if self.enable_provider_simulator is not None:
            return bool(self.enable_provider_simulator)
        return True

    @model_validator(mode="after")
    def _validate_security_posture(self) -> "Settings":
        if len(self.jwt_secret_key) < 32:
            raise ValueError("jwt_secret_key must be at least 32 characters for HS256 signing safety.")
        if len(self.provider_webhook_secret) < 16:
            raise ValueError("provider_webhook_secret must be at least 16 characters.")
        if self.is_non_dev:
            if self.debug:
                raise ValueError("debug must be False outside development/test environments.")
            if not self.redis_enabled:
                raise ValueError("redis_enabled must be True outside development/test environments.")
            if self.enable_dev_otp_echo:
                raise ValueError("enable_dev_otp_echo must be False outside development/test environments.")
            if self.enable_provider_simulator is True:
                raise ValueError("enable_provider_simulator must be False outside development/test environments.")
            if len(self.provider_webhook_secret) < 32:
                raise ValueError("provider_webhook_secret must be at least 32 characters in production.")
            if not self.mfa_encryption_key or len(self.mfa_encryption_key) < 32:
                raise ValueError(
                    "mfa_encryption_key must be independently configured (>= 32 characters) in production."
                )
            if self.jwt_secret_key == self.provider_webhook_secret:
                raise ValueError("jwt_secret_key and provider_webhook_secret must be distinct in production.")
            if self.mfa_encryption_key in (self.jwt_secret_key, self.provider_webhook_secret):
                raise ValueError(
                    "mfa_encryption_key must be distinct from jwt_secret_key and provider_webhook_secret."
                )
            for label, secret in (
                ("jwt_secret_key", self.jwt_secret_key),
                ("provider_webhook_secret", self.provider_webhook_secret),
                ("mfa_encryption_key", self.mfa_encryption_key),
            ):
                low = secret.lower()
                if any(marker in low for marker in _PLACEHOLDER_SECRET_MARKERS):
                    raise ValueError(f"Default/placeholder secret forbidden for {label} in production.")
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached singleton Settings instance."""
    return Settings()
