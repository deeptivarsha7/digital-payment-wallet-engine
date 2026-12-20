"""Security tests: Auth, Refresh Token Rotation/Reuse, Lockout, MFA, IDOR, RBAC, Forged Webhooks."""
import asyncio
import time
import uuid

import pyotp
import pytest
from httpx import AsyncClient
from sqlalchemy import update

from nexora.core.database import get_session_factory
from nexora.core.rate_limit import rate_limiter
from nexora.modules.user.models import User
from tests.conftest import register_and_login


@pytest.mark.asyncio
async def test_auth_refresh_rotation_and_reuse_revokes_family(client: AsyncClient):
    reg = await register_and_login(
        client, email="alice.sec@nexora.dev", phone="+919111111111", full_name="Alice Sec"
    )
    assert "refresh_token" not in reg  # Refresh credentials never exposed to browser JS
    at1 = reg["access_token"]
    rt1_cookie = client.cookies.get("nexora_refresh")
    csrf1 = client.cookies.get("nexora_csrf")
    assert rt1_cookie is not None and csrf1 is not None

    # Missing CSRF token on cookie refresh must be rejected
    bad_csrf = await client.post("/api/v1/auth/refresh")
    assert bad_csrf.status_code == 403
    assert bad_csrf.json()["error"]["code"] == "CSRF_TOKEN_INVALID"

    r1 = await client.post("/api/v1/auth/refresh", headers={"X-CSRF-Token": csrf1})
    assert r1.status_code == 200
    assert "refresh_token" not in r1.json()
    rt2_cookie = client.cookies.get("nexora_refresh")
    csrf2 = client.cookies.get("nexora_csrf")
    at2 = r1.json()["access_token"]
    assert rt2_cookie is not None and rt2_cookie != rt1_cookie

    # Replay of already-rotated cookie triggers reuse detection & family revocation
    replay = await client.post(
        "/api/v1/auth/refresh",
        headers={
            "X-CSRF-Token": csrf1,
            "Cookie": f"nexora_refresh={rt1_cookie}; nexora_csrf={csrf1}",
        },
    )
    assert replay.status_code == 401
    assert replay.json()["error"]["code"] == "TOKEN_REUSE_DETECTED"

    # Follow-up refresh with child cookie rt2 now fails because whole family is revoked
    r2 = await client.post(
        "/api/v1/auth/refresh",
        headers={
            "X-CSRF-Token": csrf2,
            "Cookie": f"nexora_refresh={rt2_cookie}; nexora_csrf={csrf2}",
        },
    )
    assert r2.status_code == 401
    me = await client.get("/api/v1/users/me", headers={"Authorization": f"Bearer {at2}"})
    assert me.status_code == 401
    me1 = await client.get("/api/v1/users/me", headers={"Authorization": f"Bearer {at1}"})
    assert me1.status_code == 401


@pytest.mark.asyncio
async def test_concurrent_refresh_rotation_and_security_bindings(client: AsyncClient):
    u = await register_and_login(
        client, email="multitab@nexora.dev", phone="+919111111199", full_name="Multi Tab"
    )
    at_s1 = u["access_token"]
    rt_cookie = client.cookies.get("nexora_refresh")
    csrf = client.cookies.get("nexora_csrf")
    assert rt_cookie and csrf

    # Session 2 login for step-up session-binding test
    login_s2 = await client.post(
        "/api/v1/auth/login",
        json={"email": "multitab@nexora.dev", "password": "StrongPass@123", "device_name": "Tab 2"},
    )
    assert login_s2.status_code == 200
    at_s2 = login_s2.json()["access_token"]

    # Step-up token obtained in Session 1 must fail when presented on Session 2
    step_s1 = await client.post(
        "/api/v1/auth/step-up",
        headers={"Authorization": f"Bearer {at_s1}"},
        json={"password": "StrongPass@123"},
    )
    assert step_s1.status_code == 200
    cross_sess = await client.get(
        "/api/v1/users/me",
        headers={
            "Authorization": f"Bearer {at_s2}",
            "X-Step-Up-Token": step_s1.json()["step_up_token"],
        },
    )
    assert cross_sess.status_code == 401
    assert cross_sess.json()["error"]["code"] == "STEP_UP_SESSION_MISMATCH"

    # WebSocket single-use ticket: issued via auth API, consumed once, replay rejected
    ws_tkt_res = await client.post(
        "/api/v1/auth/ws-ticket",
        headers={"Authorization": f"Bearer {at_s1}"},
    )
    assert ws_tkt_res.status_code == 200
    tkt = ws_tkt_res.json()["ticket"]
    consumed = await rate_limiter.consume_ws_ticket(tkt)
    assert consumed is not None and consumed["user_id"] == u["user"]["id"]
    assert await rate_limiter.consume_ws_ticket(tkt) is None

    # Concurrent multi-tab refresh with the exact same refresh token: strictly 1 winner
    async def _try_refresh():
        return await client.post(
            "/api/v1/auth/refresh",
            headers={
                "X-CSRF-Token": csrf,
                "Cookie": f"nexora_refresh={rt_cookie}; nexora_csrf={csrf}",
            },
        )

    results = await asyncio.gather(*[_try_refresh() for _ in range(5)])
    codes = [r.status_code for r in results]
    assert codes.count(200) == 1
    assert codes.count(401) == 4


@pytest.mark.asyncio
async def test_account_lockout_and_mfa_flow(client: AsyncClient):
    reg = await register_and_login(
        client, email="mfa.user@nexora.dev", phone="+919111111112", full_name="MFA User"
    )
    token = reg["access_token"]

    setup = await client.post("/api/v1/auth/mfa/setup", headers={"Authorization": f"Bearer {token}"})
    assert setup.status_code == 200
    secret = setup.json()["secret"]
    enable = await client.post(
        "/api/v1/auth/mfa/enable",
        headers={"Authorization": f"Bearer {token}"},
        json={"code": pyotp.TOTP(secret).now()},
    )
    assert enable.status_code == 200 and enable.json()["mfa_enabled"] is True

    no_mfa = await client.post(
        "/api/v1/auth/login",
        json={"email": "mfa.user@nexora.dev", "password": "StrongPass@123"},
    )
    assert no_mfa.status_code == 401
    assert no_mfa.json()["error"]["code"] == "MFA_REQUIRED"

    ok_mfa = await client.post(
        "/api/v1/auth/login",
        json={
            "email": "mfa.user@nexora.dev",
            "password": "StrongPass@123",
            "totp_code": pyotp.TOTP(secret).at(int(time.time()) + 30),
        },
    )
    assert ok_mfa.status_code == 200

    for _ in range(5):
        await client.post(
            "/api/v1/auth/login",
            json={"email": "mfa.user@nexora.dev", "password": "WrongPassword!"},
        )
    locked = await client.post(
        "/api/v1/auth/login",
        json={
            "email": "mfa.user@nexora.dev",
            "password": "StrongPass@123",
            "totp_code": pyotp.TOTP(secret).at(int(time.time()) + 60),
        },
    )
    assert locked.status_code == 403
    assert locked.json()["error"]["code"] == "ACCOUNT_LOCKED"


@pytest.mark.asyncio
async def test_idor_rbac_and_forged_webhook_blocked(client: AsyncClient):
    u1 = await register_and_login(
        client, email="u1@nexora.dev", phone="+919111111113", full_name="User One"
    )
    u2 = await register_and_login(
        client, email="u2@nexora.dev", phone="+919111111114", full_name="User Two"
    )

    idor_bal = await client.get(
        f"/api/v1/wallets/{u1['default_wallet_id']}/balance",
        headers={"Authorization": f"Bearer {u2['access_token']}"},
    )
    assert idor_bal.status_code == 403

    idor_freeze = await client.post(
        f"/api/v1/wallets/{u1['default_wallet_id']}/freeze",
        headers={"Authorization": f"Bearer {u2['access_token']}"},
        json={"reason": "malicious"},
    )
    assert idor_freeze.status_code == 403

    admin_attempt = await client.get(
        "/api/v1/admin/overview",
        headers={"Authorization": f"Bearer {u1['access_token']}"},
    )
    assert admin_attempt.status_code == 403

    forged = await client.post(
        "/api/v1/webhooks/provider",
        headers={"X-Nexora-Timestamp": "1700000000", "X-Nexora-Signature": "bad"},
        json={"provider_event_id": "evt-forged", "provider_reference": "FND-123", "status": "SUCCEEDED"},
    )
    assert forged.status_code == 401

    assert admin_attempt.headers.get("X-Content-Type-Options") == "nosniff"
    assert admin_attempt.headers.get("X-Frame-Options") == "DENY"
    assert admin_attempt.headers.get("X-Request-ID") is not None

    factory = get_session_factory()
    async with factory() as db:
        await db.execute(update(User).where(User.id == uuid.UUID(u1["user"]["id"])).values(role="ADMIN"))
        await db.commit()
    ok_admin = await client.get(
        "/api/v1/admin/overview",
        headers={"Authorization": f"Bearer {u1['access_token']}"},
    )
    assert ok_admin.status_code == 200

    # Resend & verify phone OTP + authorized wallet freeze & step-up unfreeze
    otp_res = await client.post(
        "/api/v1/auth/resend-otp?channel=phone",
        headers={"Authorization": f"Bearer {u2['access_token']}"},
    )
    assert otp_res.status_code == 200
    ver_res = await client.post(
        "/api/v1/auth/verify-otp",
        headers={"Authorization": f"Bearer {u2['access_token']}"},
        json={"channel": "phone", "otp": otp_res.json()["dev_otp"]},
    )
    assert ver_res.status_code == 200 and ver_res.json()["phone_verified"] is True

    frz = await client.post(
        f"/api/v1/wallets/{u2['default_wallet_id']}/freeze",
        headers={"Authorization": f"Bearer {u2['access_token']}"},
        json={"reason": "Lost phone temporarily"},
    )
    assert frz.status_code == 200 and frz.json()["status"] == "FROZEN"

    unfrz_no_step = await client.post(
        f"/api/v1/wallets/{u2['default_wallet_id']}/unfreeze",
        headers={"Authorization": f"Bearer {u2['access_token']}"},
    )
    assert unfrz_no_step.status_code == 428

    step = await client.post(
        "/api/v1/auth/step-up",
        headers={"Authorization": f"Bearer {u2['access_token']}"},
        json={"password": "StrongPass@123"},
    )
    unfrz_ok = await client.post(
        f"/api/v1/wallets/{u2['default_wallet_id']}/unfreeze",
        headers={
            "Authorization": f"Bearer {u2['access_token']}",
            "X-Step-Up-Token": step.json()["step_up_token"],
        },
    )
    assert unfrz_ok.status_code == 200 and unfrz_ok.json()["status"] == "ACTIVE"
