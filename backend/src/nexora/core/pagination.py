"""Opaque keyset cursor pagination helpers for high-volume transaction and audit endpoints."""

import base64
import json
import uuid
from datetime import datetime

from nexora.core.exceptions import ValidationError


def encode_cursor(created_at: datetime, row_id: uuid.UUID) -> str:
    payload = {"ts": created_at.isoformat(), "id": str(row_id)}
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        decoded = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        ts = datetime.fromisoformat(decoded["ts"])
        row_id = uuid.UUID(decoded["id"])
        return ts, row_id
    except Exception as exc:
        raise ValidationError("INVALID_CURSOR", "Invalid pagination cursor.") from exc
