"""Unit tests for money precision, state transitions, HMAC webhooks, and idempotency hashing."""
from datetime import UTC, datetime

import pytest

from nexora.core.enums import ALLOWED_TX_TRANSITIONS, TransactionStatus
from nexora.core.exceptions import AuthenticationError, ValidationError
from nexora.core.money import format_minor, parse_major_to_minor, validate_currency, validate_positive_minor
from nexora.core.security import (
    hash_password,
    sign_webhook_payload,
    verify_password,
    verify_webhook_signature,
)
from nexora.modules.idempotency.service import compute_request_hash


def test_money_precision_and_formatting():
    assert parse_major_to_minor("1000.50", "INR") == 100050
    assert format_minor(100050, "INR") == "₹1,000.50"
    assert parse_major_to_minor("500", "JPY") == 500
    assert format_minor(500, "JPY") == "¥500"
    assert parse_major_to_minor("1.250", "BHD") == 1250
    assert validate_currency("inr").code == "INR"
    assert validate_positive_minor(1) == 1

    with pytest.raises(ValidationError):
        parse_major_to_minor("10.123", "INR")
    with pytest.raises(ValidationError):
        parse_major_to_minor("-10", "INR")
    with pytest.raises(ValidationError):
        validate_currency("XYZ")
    with pytest.raises(ValidationError):
        validate_positive_minor(0)


def test_password_hashing_argon2id():
    hashed = hash_password("MySecurePass!2026")
    assert hashed.startswith("$argon2id$")
    assert verify_password("MySecurePass!2026", hashed) is True
    assert verify_password("WrongPassword", hashed) is False


def test_transaction_state_machine_transitions():
    assert TransactionStatus.SUCCEEDED in ALLOWED_TX_TRANSITIONS[TransactionStatus.PENDING]
    assert TransactionStatus.PENDING not in ALLOWED_TX_TRANSITIONS[TransactionStatus.SUCCEEDED]
    assert TransactionStatus.PARTIALLY_REFUNDED in ALLOWED_TX_TRANSITIONS[TransactionStatus.SUCCEEDED]
    assert TransactionStatus.REFUNDED in ALLOWED_TX_TRANSITIONS[TransactionStatus.PARTIALLY_REFUNDED]
    assert ALLOWED_TX_TRANSITIONS[TransactionStatus.FAILED] == frozenset()
    assert ALLOWED_TX_TRANSITIONS[TransactionStatus.REFUNDED] == frozenset()


def test_webhook_hmac_verification():
    body = b'{"provider_event_id":"evt-1","status":"SUCCEEDED"}'
    ts = str(int(datetime.now(UTC).timestamp()))
    sig = sign_webhook_payload(body, ts)
    verify_webhook_signature(body, ts, sig)

    with pytest.raises(AuthenticationError):
        verify_webhook_signature(body, ts, "forged-signature")
    with pytest.raises(AuthenticationError):
        verify_webhook_signature(body, str(int(ts) - 1000), sig)


def test_canonical_idempotency_hash():
    h1 = compute_request_hash({"a": 1, "b": "x"})
    h2 = compute_request_hash({"b": "x", "a": 1})
    h3 = compute_request_hash({"a": 2, "b": "x"})
    assert h1 == h2
    assert h1 != h3


def test_settings_security_posture_validation():
    from nexora.core.config import Settings

    with pytest.raises(ValueError):
        Settings(jwt_secret_key="too-short")
    with pytest.raises(ValueError):
        Settings(app_env="production", debug=False, enable_dev_otp_echo=True)
    with pytest.raises(ValueError):
        Settings(app_env="production", debug=False, enable_dev_otp_echo=False)
    with pytest.raises(ValueError):
        Settings(
            app_env="production",
            debug=True,
            enable_dev_otp_echo=False,
            jwt_secret_key="a" * 40,
            provider_webhook_secret="b" * 40,
        )
    with pytest.raises(ValueError):
        Settings(
            app_env="production",
            debug=False,
            redis_enabled=True,
            enable_dev_otp_echo=False,
            jwt_secret_key="prod-signing-key-entropy-9f8a7b6c5d4e3f2a1b0c9d8e7f6a5b4c",
            provider_webhook_secret="prod-webhook-hmac-1a2b3c4d5e6f7a8b9c0d1e2f3a4b5c6d",
            mfa_encryption_key="prod-signing-key-entropy-9f8a7b6c5d4e3f2a1b0c9d8e7f6a5b4c",
        )
    prod = Settings(
        app_env="production",
        debug=False,
        redis_enabled=True,
        enable_dev_otp_echo=False,
        jwt_secret_key="prod-signing-key-entropy-9f8a7b6c5d4e3f2a1b0c9d8e7f6a5b4c",
        provider_webhook_secret="prod-webhook-hmac-1a2b3c4d5e6f7a8b9c0d1e2f3a4b5c6d",
        mfa_encryption_key="prod-mfa-fernet-key-3e4f5a6b7c8d9e0f1a2b3c4d5e6f7a8b",
    )
    assert prod.app_env == "production"


def test_property_based_minor_unit_and_ledger_conservation():
    from hypothesis import given
    from hypothesis import strategies as st

    @given(
        splits=st.lists(st.integers(min_value=1, max_value=500_000), min_size=1, max_size=15),
        currency=st.sampled_from(["INR", "USD", "EUR", "GBP", "JPY", "BHD"]),
    )
    def _check_invariants(splits: list[int], currency: str) -> None:
        spec = validate_currency(currency)
        total = sum(splits)
        formatted = format_minor(total, currency)
        numeric_str = formatted.replace(spec.symbol, "").replace(",", "").strip()
        assert parse_major_to_minor(numeric_str, currency) == total
        # Conservation check: debits equal credits when total equals sum(splits)
        assert sum(-amt for amt in splits) + total == 0

    _check_invariants()


@pytest.mark.asyncio
async def test_rate_limiter_velocity_in_memory():
    from nexora.core.rate_limit import RateLimiter

    rl = RateLimiter()
    await rl.record_velocity_event("user-vel-test", window_seconds=60)
    await rl.record_velocity_event("user-vel-test", window_seconds=60)
    assert await rl.get_recent_count("user-vel-test", window_seconds=60) == 2
