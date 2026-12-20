"""Tests for holds, bank withdrawal failure release, duplicate/out-of-order webhooks, and step-up risk."""
import secrets
import uuid

import pytest
from httpx import AsyncClient

from nexora.modules.provider_sim.service import build_signed_webhook
from tests.conftest import fund_wallet_instant, register_and_login


@pytest.mark.asyncio
async def test_withdrawal_failure_releases_hold_and_duplicate_webhook_ignored(client: AsyncClient):
    u = await register_and_login(
        client, email="wdr.fail@nexora.dev", phone="+919444444441", full_name="Hold User"
    )
    token = u["access_token"]
    wid = u["default_wallet_id"]
    await fund_wallet_instant(client, token=token, amount_minor=300_000)

    # Withdrawal fails at bank -> hold must be released and available balance restored!
    fail_wdr = await client.post(
        "/api/v1/withdrawals",
        headers={"Authorization": f"Bearer {token}", "Idempotency-Key": str(uuid.uuid4())},
        json={"amount_minor": 100_000, "currency": "INR", "sim_mode": "FAIL"},
    )
    assert fail_wdr.status_code == 201
    assert fail_wdr.json()["status"] == "FAILED"
    assert fail_wdr.json()["hold_status"] == "RELEASED"

    bal = (await client.get(f"/api/v1/wallets/{wid}/balance", headers={"Authorization": f"Bearer {token}"})).json()
    assert bal["available_balance_minor"] == 300_000
    assert bal["held_balance_minor"] == 0

    # Withdrawal enters TIMEOUT (remains PENDING with active hold!) -> duplicate & out-of-order webhooks
    pending_wdr = await client.post(
        "/api/v1/withdrawals",
        headers={"Authorization": f"Bearer {token}", "Idempotency-Key": str(uuid.uuid4())},
        json={"amount_minor": 100_000, "currency": "INR", "sim_mode": "TIMEOUT"},
    )
    assert pending_wdr.status_code == 201
    assert pending_wdr.json()["status"] == "UNKNOWN"
    assert pending_wdr.json()["hold_status"] == "ACTIVE"
    pref = pending_wdr.json()["provider_reference"]

    bal_mid = (await client.get(f"/api/v1/wallets/{wid}/balance", headers={"Authorization": f"Bearer {token}"})).json()
    assert bal_mid["available_balance_minor"] == 200_000
    assert bal_mid["held_balance_minor"] == 100_000
    assert bal_mid["total_balance_minor"] == 300_000

    # Deliver signed SUCCEEDED webhook twice (same provider_event_id)
    evt_id = f"evt-{secrets.token_hex(6)}"
    raw, hdrs = build_signed_webhook(
        provider_event_id=evt_id,
        provider_reference=pref,
        event_type="WITHDRAWAL_SUCCEEDED",
        operation_type="WITHDRAWAL",
        amount_minor=100_000,
        currency="INR",
        status="SUCCEEDED",
    )
    w1 = await client.post("/api/v1/webhooks/provider", content=raw, headers={**hdrs, "Content-Type": "application/json"})
    assert w1.status_code == 200 and w1.json()["status"] == "PROCESSED"

    w2 = await client.post("/api/v1/webhooks/provider", content=raw, headers={**hdrs, "Content-Type": "application/json"})
    assert w2.status_code == 200 and w2.json()["status"] == "DUPLICATE_IGNORED"

    # Out-of-order FAILED webhook arriving AFTER SUCCEEDED is rejected cleanly
    raw_fail, hdrs_fail = build_signed_webhook(
        provider_event_id=f"evt-{secrets.token_hex(6)}",
        provider_reference=pref,
        event_type="WITHDRAWAL_FAILED",
        operation_type="WITHDRAWAL",
        amount_minor=100_000,
        currency="INR",
        status="FAILED",
    )
    w_ooo = await client.post("/api/v1/webhooks/provider", content=raw_fail, headers={**hdrs_fail, "Content-Type": "application/json"})
    assert w_ooo.status_code == 200
    assert w_ooo.json()["status"] == "REJECTED_OUT_OF_ORDER_TRANSITION"

    bal_end = (await client.get(f"/api/v1/wallets/{wid}/balance", headers={"Authorization": f"Bearer {token}"})).json()
    assert bal_end["available_balance_minor"] == 200_000
    assert bal_end["held_balance_minor"] == 0

    # Webhook payload amount mismatch (signed with valid key) is rejected 409 without touching funds
    fnd_timeout = await client.post(
        "/api/v1/funding",
        headers={"Authorization": f"Bearer {token}", "Idempotency-Key": str(uuid.uuid4())},
        json={"amount_minor": 50_000, "currency": "INR", "sim_mode": "TIMEOUT"},
    )
    assert fnd_timeout.status_code == 201
    fnd_pref = fnd_timeout.json()["provider_reference"]

    tampered_amt_raw, tampered_amt_hdrs = build_signed_webhook(
        provider_event_id=f"evt-{secrets.token_hex(6)}",
        provider_reference=fnd_pref,
        event_type="FUNDING_SUCCEEDED",
        operation_type="FUNDING",
        amount_minor=999_900,
        currency="INR",
        status="SUCCEEDED",
    )
    mismatch_res = await client.post(
        "/api/v1/webhooks/provider",
        content=tampered_amt_raw,
        headers={**tampered_amt_hdrs, "Content-Type": "application/json"},
    )
    assert mismatch_res.status_code == 409
    assert mismatch_res.json()["status"] == "REJECTED_AMOUNT_MISMATCH"
    bal_unchanged = (
        await client.get(f"/api/v1/wallets/{wid}/balance", headers={"Authorization": f"Bearer {token}"})
    ).json()
    assert bal_unchanged["available_balance_minor"] == 200_000


@pytest.mark.asyncio
async def test_risk_step_up_auth_and_frozen_wallet_block(client: AsyncClient):
    ua = await register_and_login(
        client, email="risk.a@nexora.dev", phone="+919444444442", full_name="Risk A"
    )
    await register_and_login(
        client, email="risk.b@nexora.dev", phone="+919444444443", full_name="Risk B"
    )
    await fund_wallet_instant(client, token=ua["access_token"], amount_minor=6_000_000)  # ₹60,000

    # Transfer ₹30,000 to first-time recipient triggers REQUIRE_STEP_UP_AUTH (428)
    challenged = await client.post(
        "/api/v1/transfers",
        headers={"Authorization": f"Bearer {ua['access_token']}", "Idempotency-Key": str(uuid.uuid4())},
        json={"recipient_email": "risk.b@nexora.dev", "amount_minor": 3_000_000, "currency": "INR"},
    )
    assert challenged.status_code == 428
    assert challenged.json()["error"]["code"] == "RISK_REQUIRE_STEP_UP_AUTH"

    # Obtain step-up token and retry
    step = await client.post(
        "/api/v1/auth/step-up",
        headers={"Authorization": f"Bearer {ua['access_token']}"},
        json={"password": "StrongPass@123"},
    )
    assert step.status_code == 200
    step_tok = step.json()["step_up_token"]

    ok = await client.post(
        "/api/v1/transfers",
        headers={
            "Authorization": f"Bearer {ua['access_token']}",
            "Idempotency-Key": str(uuid.uuid4()),
            "X-Step-Up-Token": step_tok,
        },
        json={"recipient_email": "risk.b@nexora.dev", "amount_minor": 3_000_000, "currency": "INR"},
    )
    assert ok.status_code == 201

    # Freeze wallet -> blocks outgoing transfer
    frz = await client.post(
        f"/api/v1/wallets/{ua['default_wallet_id']}/freeze",
        headers={"Authorization": f"Bearer {ua['access_token']}"},
        json={"reason": "Suspicious activity"},
    )
    assert frz.status_code == 200 and frz.json()["status"] == "FROZEN"

    blocked = await client.post(
        "/api/v1/transfers",
        headers={"Authorization": f"Bearer {ua['access_token']}", "Idempotency-Key": str(uuid.uuid4())},
        json={"recipient_email": "risk.b@nexora.dev", "amount_minor": 10_000, "currency": "INR"},
    )
    assert blocked.status_code == 403
    assert "WALLET_STATUS_FROZEN" in blocked.json()["error"]["details"]["reason_codes"]
