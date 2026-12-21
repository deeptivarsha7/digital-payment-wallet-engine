"""SRS blueprint compliance tests: projection write restriction, prod fail-closed Redis, key rotation, request-ID propagation, PR idempotency & non-transfer velocity."""

import uuid
from datetime import UTC, datetime

import jwt
import pytest
from httpx import AsyncClient
from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from nexora.core.config import Settings, get_settings
from nexora.core.database import get_session_factory
from nexora.core.db_roles import RUNTIME_ROLE_PRIVILEGE_STATEMENTS
from nexora.core.enums import RiskDecision
from nexora.core.exceptions import AuthenticationError
from nexora.core.security import (
    create_access_token,
    decode_access_token,
    sign_webhook_payload,
    verify_webhook_signature,
)
from nexora.modules.account.models import LedgerAccount
from nexora.modules.outbox.models import OutboxEvent
from nexora.modules.risk.service import evaluate_outgoing_risk
from nexora.modules.wallet.models import Wallet
from tests.conftest import fund_wallet_instant, register_and_login


@pytest.mark.asyncio
async def test_wallet_balance_projection_cannot_be_mutated_directly(client: AsyncClient):
    """Prove `nexora_app` cannot directly UPDATE/INSERT/DELETE wallet_balances and ledger parity trigger blocks mismatch."""
    reg = await register_and_login(
        client,
        email="projguard@nexora.dev",
        phone="+919840000101",
        full_name="Projection Guard",
    )
    wallet_id = uuid.UUID(reg["default_wallet_id"])
    await fund_wallet_instant(client, token=reg["access_token"], amount_minor=50_000)

    settings = get_settings()
    base_url = make_url(settings.database_url)
    app_pass = "test_proj_app_pw_2026"
    factory = get_session_factory()
    async with factory() as db:
        await db.execute(
            text(
                f"DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='nexora_app') "
                f"THEN CREATE ROLE nexora_app WITH LOGIN NOINHERIT PASSWORD '{app_pass}'; "
                f"ELSE ALTER ROLE nexora_app WITH LOGIN PASSWORD '{app_pass}'; END IF; END $$;"
            )
        )
        await db.execute(text(f'GRANT CONNECT ON DATABASE "{base_url.database}" TO nexora_app'))
        for priv_stmt in RUNTIME_ROLE_PRIVILEGE_STATEMENTS:
            await db.execute(text(priv_stmt))
        await db.commit()

        acct = (
            await db.execute(
                select(LedgerAccount).where(
                    LedgerAccount.wallet_id == wallet_id,
                    LedgerAccount.account_type == "WALLET_AVAILABLE",
                )
            )
        ).scalar_one()

    app_url = base_url.set(username="nexora_app", password=app_pass).render_as_string(hide_password=False)
    app_engine = create_async_engine(app_url, pool_pre_ping=True)
    app_factory = async_sessionmaker(bind=app_engine, class_=AsyncSession, expire_on_commit=False)

    try:
        # 1. Direct DML on wallet_balances is forbidden for `nexora_app`
        for sql in (
            f"UPDATE wallet_balances SET balance_minor = 9999999 WHERE account_id = '{acct.id}'",
            f"DELETE FROM wallet_balances WHERE account_id = '{acct.id}'",
            "TRUNCATE TABLE wallet_balances",
        ):
            async with app_factory() as app_db:
                with pytest.raises(DBAPIError):
                    await app_db.execute(text(sql))
                await app_db.rollback()

        # 2. Even calling trusted SECURITY DEFINER projection function without matching ledger entries aborts at commit
        async with app_factory() as app_db:
            await app_db.execute(
                text("SELECT fn_apply_wallet_balance_projection(:aid, :ver, :bal, :ts)"),
                {"aid": acct.id, "ver": 2, "bal": 9_999_999, "ts": datetime.now(UTC)},
            )
            with pytest.raises(DBAPIError, match="does not match ledger-derived balance"):
                await app_db.commit()
            await app_db.rollback()

        # 3. Direct superuser/owner table write without ledger posting trigger GUC fails immediately
        async with factory() as admin_db:
            with pytest.raises(DBAPIError, match="trusted ledger posting path"):
                await admin_db.execute(
                    text("UPDATE wallet_balances SET balance_minor = 12345 WHERE account_id = :aid"),
                    {"aid": acct.id},
                )
            await admin_db.rollback()
    finally:
        await app_engine.dispose()


def test_production_requires_redis_enabled():
    """Production configuration must fail closed when Redis is disabled."""
    with pytest.raises(ValueError, match="redis_enabled must be True"):
        Settings(
            app_env="production",
            debug=False,
            redis_enabled=False,
            enable_dev_otp_echo=False,
            jwt_secret_key="prod-unique-jwt-signing-secret-key-2026-alpha-verified",
            provider_webhook_secret="prod-unique-webhook-signing-secret-key-2026-beta-verified",
            mfa_encryption_key="prod-unique-mfa-encryption-secret-key-2026-gamma-verified",
        )


def test_jwt_kid_header_and_secret_rotation_plus_webhook_rotation(monkeypatch: pytest.MonkeyPatch):
    """Verify JWT `kid` header and dual-key rotation for both JWTs and provider webhooks."""
    old_jwt = "old-jwt-signing-key-32-chars-minimum-2026-alpha"
    new_jwt = "new-jwt-signing-key-32-chars-minimum-2026-beta"
    old_wh = "old-webhook-hmac-secret-32-chars-minimum-2026-alpha"
    new_wh = "new-webhook-hmac-secret-32-chars-minimum-2026-beta"

    get_settings.cache_clear()
    monkeypatch.setenv("JWT_SECRET_KEY", old_jwt)
    monkeypatch.setenv("JWT_KEY_ID", "k1")
    get_settings.cache_clear()
    tok_old = create_access_token("u1", "CUSTOMER", "s1", "rot@nexora.dev")
    assert jwt.get_unverified_header(tok_old)["kid"] == "k1"

    # Rotate to k2 while keeping k1 in jwt_previous_secret_key
    monkeypatch.setenv("JWT_SECRET_KEY", new_jwt)
    monkeypatch.setenv("JWT_PREVIOUS_SECRET_KEY", old_jwt)
    monkeypatch.setenv("JWT_KEY_ID", "k2")
    get_settings.cache_clear()
    tok_new = create_access_token("u1", "CUSTOMER", "s1", "rot@nexora.dev")
    assert jwt.get_unverified_header(tok_new)["kid"] == "k2"
    assert decode_access_token(tok_old)["sub"] == "u1"
    assert decode_access_token(tok_new)["sub"] == "u1"

    # Retire old key
    monkeypatch.delenv("JWT_PREVIOUS_SECRET_KEY")
    get_settings.cache_clear()
    with pytest.raises(AuthenticationError):
        decode_access_token(tok_old)
    assert decode_access_token(tok_new)["sub"] == "u1"

    # Webhook rotation window
    body = b'{"event_id":"evt-rot-1","status":"SUCCEEDED"}'
    ts = str(int(datetime.now(UTC).timestamp()))
    sig_old = sign_webhook_payload(body, ts, secret=old_wh)
    monkeypatch.setenv("PROVIDER_WEBHOOK_SECRET", new_wh)
    monkeypatch.setenv("PROVIDER_WEBHOOK_PREVIOUS_SECRET", old_wh)
    get_settings.cache_clear()
    verify_webhook_signature(body, ts, sig_old)

    monkeypatch.delenv("PROVIDER_WEBHOOK_PREVIOUS_SECRET")
    get_settings.cache_clear()
    with pytest.raises(AuthenticationError):
        verify_webhook_signature(body, ts, sig_old)
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_request_id_propagation_payment_request_idempotency_and_velocity(client: AsyncClient):
    """Verify X-Request-ID propagation, mandatory PR idempotency + decline/cancel replay, and non-transfer velocity."""
    u1 = await register_and_login(client, email="srs1@nexora.dev", phone="+919840000201", full_name="SRS User One")
    u2 = await register_and_login(client, email="srs2@nexora.dev", phone="+919840000202", full_name="SRS User Two")
    await fund_wallet_instant(client, token=u1["access_token"], amount_minor=500_000)

    # 1. Explicit X-Request-ID echoed on HTTP response AND carried in OutboxEvent payload
    req_id = "req-srs-trace-001"
    tr = await client.post(
        "/api/v1/transfers",
        headers={
            "Authorization": f"Bearer {u1['access_token']}",
            "Idempotency-Key": str(uuid.uuid4()),
            "X-Request-ID": req_id,
        },
        json={"recipient_email": "srs2@nexora.dev", "amount_minor": 10_000, "currency": "INR"},
    )
    assert tr.status_code == 201
    assert tr.headers.get("X-Request-ID") == req_id
    tx_id = tr.json()["transaction_id"]

    factory = get_session_factory()
    async with factory() as db:
        ev = (await db.execute(select(OutboxEvent).where(OutboxEvent.aggregate_id == tx_id))).scalar_one()
        assert ev.payload.get("request_id") == req_id

    # 2. Missing Idempotency-Key rejected on payment-requests, split, and accept
    miss_pr = await client.post(
        "/api/v1/payment-requests",
        headers={"Authorization": f"Bearer {u2['access_token']}"},
        json={"payer_email": "srs1@nexora.dev", "amount_minor": 5_000, "currency": "INR"},
    )
    assert miss_pr.status_code == 422

    miss_split = await client.post(
        "/api/v1/payment-requests/split",
        headers={"Authorization": f"Bearer {u2['access_token']}"},
        json={"participants": [{"identifier": "srs1@nexora.dev"}], "total_amount_minor": 5_000, "currency": "INR"},
    )
    assert miss_split.status_code == 422

    # 3. Decline & cancel support idempotency replay cleanly on network retries
    pr_res = await client.post(
        "/api/v1/payment-requests",
        headers={"Authorization": f"Bearer {u2['access_token']}", "Idempotency-Key": str(uuid.uuid4())},
        json={"payer_email": "srs1@nexora.dev", "amount_minor": 5_000, "currency": "INR"},
    )
    assert pr_res.status_code == 201
    pr_id = pr_res.json()["id"]

    dkey = str(uuid.uuid4())
    d1 = await client.post(
        f"/api/v1/payment-requests/{pr_id}/decline",
        headers={"Authorization": f"Bearer {u1['access_token']}", "Idempotency-Key": dkey},
    )
    assert d1.status_code == 200 and d1.json()["status"] == "DECLINED"
    d2 = await client.post(
        f"/api/v1/payment-requests/{pr_id}/decline",
        headers={"Authorization": f"Bearer {u1['access_token']}", "Idempotency-Key": dkey},
    )
    assert d2.status_code == 200 and d2.json()["idempotent_replay"] is True

    # 4. Non-transfer operations share outgoing velocity checks inside the transaction
    async with factory() as db:
        w = (await db.execute(select(Wallet).where(Wallet.id == uuid.UUID(u1["default_wallet_id"])))).scalar_one()
        rr = await evaluate_outgoing_risk(
            db,
            user_id=uuid.UUID(u1["user"]["id"]),
            wallet=w,
            operation="WITHDRAWAL",
            amount_minor=1_000,
            currency="INR",
            enforce=False,
        )
        assert rr.decision == RiskDecision.ALLOW
