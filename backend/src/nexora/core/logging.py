import json
import logging
import re
import sys
from contextvars import ContextVar
from typing import Any

request_id_ctx: ContextVar[str] = ContextVar("request_id", default="-")
_URL_SECRET_RE = re.compile(r"([?&](?:ticket|token|refresh_token|access_token)=)[^&\s\"]+", re.IGNORECASE)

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


def sanitize_validation_issues(errors: Any) -> list[dict[str, Any]]:
    """Strip raw submitted input values and stringify non-JSON error contexts cleanly."""
    cleaned: list[dict[str, Any]] = []
    for err in errors or ():
        if isinstance(err, dict):
            item: dict[str, Any] = {}
            for k, v in err.items():
                if k == "input":
                    continue
                if k == "ctx" and isinstance(v, dict):
                    item[k] = {
                        ck: str(cv) if isinstance(cv, BaseException) else cv
                        for ck, cv in v.items()
                    }
                elif isinstance(v, BaseException):
                    item[k] = str(v)
                else:
                    item[k] = v
            cleaned.append(item)
    return cleaned


class _TicketRedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = _URL_SECRET_RE.sub(r"\1***REDACTED***", record.msg)
        if record.args and isinstance(record.args, tuple):
            record.args = tuple(
                _URL_SECRET_RE.sub(r"\1***REDACTED***", a) if isinstance(a, str) else a
                for a in record.args
            )
        return True


class JsonFormatter(logging.Formatter):
    """Structured JSON formatter including correlation request_id."""

    def format(self, record: logging.LogRecord) -> str:
        msg = _URL_SECRET_RE.sub(r"\1***REDACTED***", record.getMessage())
        payload: dict[str, Any] = {
            "timestamp": self.formatTime(record, datefmt="%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "request_id": request_id_ctx.get("-"),
            "message": msg,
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
    handler.addFilter(_TicketRedactingFilter())
    handler.setFormatter(JsonFormatter())
    root.handlers = [handler]
    # Reduce noisy SQLAlchemy engine logs unless debugging
    logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)
    logging.getLogger("uvicorn.access").setLevel(logging.INFO)
