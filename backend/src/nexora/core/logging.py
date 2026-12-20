import json
import logging
import sys
from contextvars import ContextVar
from typing import Any

request_id_ctx: ContextVar[str] = ContextVar("request_id", default="-")

REDACTED_KEYS = frozenset(
    {
        "password",
        "password_hash",
        "otp",
        "token",
        "access_token",
        "refresh_token",
        "secret",
        "mfa_secret",
        "authorization",
        "cvv",
        "card_number",
    }
)


def sanitize_log_data(data: Any) -> Any:
    """Recursively mask sensitive fields before emitting structured logs."""
    if isinstance(data, dict):
        return {
            k: ("***REDACTED***" if k.lower() in REDACTED_KEYS else sanitize_log_data(v))
            for k, v in data.items()
        }
    if isinstance(data, list):
        return [sanitize_log_data(item) for item in data]
    return data


class JsonFormatter(logging.Formatter):
    """Structured JSON formatter including correlation request_id."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": self.formatTime(record, datefmt="%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "request_id": request_id_ctx.get("-"),
            "message": record.getMessage(),
        }
        if hasattr(record, "extra_fields") and isinstance(record.extra_fields, dict):
            payload["extra"] = sanitize_log_data(record.extra_fields)
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def configure_logging(debug: bool = False) -> None:
    root = logging.getLogger()
    root.setLevel(logging.DEBUG if debug else logging.INFO)
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root.handlers = [handler]
    # Reduce noisy SQLAlchemy engine logs unless debugging
    logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)
    logging.getLogger("uvicorn.access").setLevel(logging.INFO)
