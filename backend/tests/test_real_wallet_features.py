"""End-to-end tests for real-world payment wallet workflows, resilience, PIN guard, split bills, and sync recovery."""

import asyncio
import uuid
from datetime import UTC, datetime

import pyotp
import pytest
from httpx import AsyncClient
from sqlalchemy import update

from nexora.core.database import get_session_factory
from nexora.modules.recurring.models import RecurringPayment
from nexora.modules.recurring.router import process_due_recurring_payments
from tests.conftest import fund_wallet_instant, register_and_login


def _hdr(reg: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {reg['access_token']}"}


@pytest.mark.asyncio
async def test_transaction_pin_setup_enforcement_and_lockout(
    client: AsyncClient, prepare_database: None
):
    pw = "StrongPass@123"
    sender = await register_and_login(
        client, email="pin.sender@nexora.dev", phone="+919911001101", full_name="PIN Sender", password=pw
    )
    recipient = await register_and_login(
        client, email="pin.recip@nexora.dev", phone="+919911001102", full_name="PIN Recip", password=pw
    )
    await fund_wallet_instant(client, token=sender["access_token"], amount_minor=100_000)

    # 1. Trivial PIN rejected cleanly
    bad_pin = await client.post(
        "/api/v1/auth/pin/setup",
        json={"pin": "1234", "current_password": pw, "enable_for_payments": True},
        headers=_hdr(sender),
    )
    assert bad_pin.status_code == 422
    assert bad_pin.json()["error"]["code"] == "WEAK_TRANSACTION_PIN"

    # 2. Valid 6-digit PIN configured & enforced on outgoing transfers
    ok_pin = await client.post(
        "/api/v1/auth/pin/setup",
        json={"pin": "492817", "current_password": pw, "enable_for_payments": True},
        headers=_hdr(sender),
    )
    assert ok_pin.status_code == 200
    assert ok_pin.json()["has_transaction_pin"] is True
    assert ok_pin.json()["require_pin_on_payments"] is True

    # 3. Missing X-Transaction-PIN triggers 428 TRANSACTION_PIN_REQUIRED challenge
    no_pin_tx = await client.post(
        "/api/v1/transfers",
        json={"recipient_email": recipient["user"]["email"], "amount_minor": 10_000, "currency": "INR"},
        headers={**_hdr(sender), "Idempotency-Key": str(uuid.uuid4())},
    )
    assert no_pin_tx.status_code == 428
    assert no_pin_tx.json()["error"]["code"] == "TRANSACTION_PIN_REQUIRED"

    # 4. Valid X-Transaction-PIN authorizes transfer atomically
    good_tx = await client.post(
        "/api/v1/transfers",
        json={"recipient_email": recipient["user"]["email"], "amount_minor": 10_000, "currency": "INR"},
        headers={
            **_hdr(sender),
            "Idempotency-Key": str(uuid.uuid4()),
            "X-Transaction-PIN": "492817",
        },
    )
    assert good_tx.status_code == 201

    # 5. Step-up endpoint accepts Transaction PIN when MFA is OFF
    step_pin = await client.post(
        "/api/v1/auth/step-up",
        json={"pin": "492817"},
        headers=_hdr(sender),
    )
    assert step_pin.status_code == 200
    assert "step_up_token" in step_pin.json()

    # 6. 5 incorrect PIN attempts lock the Transaction PIN cleanly and raise security alert
    for attempt in range(5):
        wrong = await client.post(
            "/api/v1/transfers",
            json={"recipient_email": recipient["user"]["email"], "amount_minor": 5_000, "currency": "INR"},
            headers={
                **_hdr(sender),
                "Idempotency-Key": str(uuid.uuid4()),
                "X-Transaction-PIN": f"99900{attempt}",
            },
        )
        assert wrong.status_code == 401
        assert wrong.json()["error"]["code"] == "INVALID_TRANSACTION_PIN"

    locked = await client.post(
        "/api/v1/transfers",
        json={"recipient_email": recipient["user"]["email"], "amount_minor": 5_000, "currency": "INR"},
        headers={
            **_hdr(sender),
            "Idempotency-Key": str(uuid.uuid4()),
            "X-Transaction-PIN": "492817",
        },
    )
    assert locked.status_code == 403
    assert locked.json()["error"]["code"] == "TRANSACTION_PIN_LOCKED"

    # Security alert notification persisted
    notes = await client.get("/api/v1/notifications", headers=_hdr(sender))
    assert any("Transaction PIN Locked" in n["title"] for n in notes.json()["items"])

    # 7. Even with a PIN configured, enabling MFA strictly blocks PIN-only step-up bypass
    setup_mfa = await client.post("/api/v1/auth/mfa/setup", headers=_hdr(sender))
    secret = setup_mfa.json()["secret"]
    totp = pyotp.TOTP(secret)
    await client.post("/api/v1/auth/mfa/enable", json={"code": totp.now()}, headers=_hdr(sender))
    bypass = await client.post(
        "/api/v1/auth/step-up",
        json={"pin": "492817"},
        headers=_hdr(sender),
    )
    assert bypass.status_code == 401
    assert bypass.json()["error"]["code"] == "MFA_REQUIRED_FOR_STEP_UP"


@pytest.mark.asyncio
async def test_handle_phone_resolution_and_cross_currency_auto_vault(
    client: AsyncClient, prepare_database: None
):
    sender = await register_and_login(
        client, email="fxsend@nexora.dev", phone="+919922001101", full_name="Handle Sender"
    )
    recip = await register_and_login(
        client, email="fxrecip@nexora.dev", phone="+919922001102", full_name="Handle Recip"
    )

    # Customize recipient handle
    upd = await client.patch(
        "/api/v1/users/me",
        json={"full_name": "Handle Recip", "pay_handle": "recip.handle"},
        headers=_hdr(recip),
    )
    assert upd.status_code == 200
    assert upd.json()["pay_handle"] == "recip.handle"

    # Search lookup by handle
    lookup = await client.get("/api/v1/users/lookup?q=@recip.handle", headers=_hdr(sender))
    assert lookup.status_code == 200
    assert lookup.json()["items"][0]["pay_handle"] == "recip.handle"

    # Sender creates a USD vault, funds it, and sends $25 USD to recipient using @handle
    # (recipient has NEVER created a USD wallet — auto-provisioned safely!)
    usd_w = await client.post(
        "/api/v1/wallets",
        json={"currency": "USD", "label": "Travel USD"},
        headers=_hdr(sender),
    )
    assert usd_w.status_code == 201
    usd_wid = usd_w.json()["id"]
    await fund_wallet_instant(
        client, token=sender["access_token"], amount_minor=10_000, wallet_id=usd_wid, currency="USD"
    )

    send_handle = await client.post(
        "/api/v1/transfers",
        json={
            "recipient_identifier": "@recip.handle",
            "source_wallet_id": usd_wid,
            "amount_minor": 2_500,
            "currency": "USD",
            "description": "USD payment via @handle",
        },
        headers={**_hdr(sender), "Idempotency-Key": str(uuid.uuid4())},
    )
    assert send_handle.status_code == 201
    assert send_handle.json()["recipient"]["pay_handle"] == "recip.handle"

    # Recipient also receives via local 10-digit phone number cleanly
    send_phone = await client.post(
        "/api/v1/transfers",
        json={
            "recipient_identifier": "9922001102",
            "source_wallet_id": usd_wid,
            "amount_minor": 1_500,
            "currency": "USD",
            "description": "USD payment via phone",
        },
        headers={**_hdr(sender), "Idempotency-Key": str(uuid.uuid4())},
    )
    assert send_phone.status_code == 201

    recip_wallets = await client.get("/api/v1/wallets", headers=_hdr(recip))
    usd_wallets = [w for w in recip_wallets.json()["items"] if w["currency"] == "USD"]
    assert len(usd_wallets) == 1
    assert usd_wallets[0]["available_balance_minor"] == 4_000


@pytest.mark.asyncio
async def test_bill_split_reminders_and_payment_method_defaults(
    client: AsyncClient, prepare_database: None
):
    host = await register_and_login(
        client, email="split.host@nexora.dev", phone="+919933001101", full_name="Split Host"
    )
    p1 = await register_and_login(
        client, email="split.p1@nexora.dev", phone="+919933001102", full_name="Split Friend 1"
    )
    p2 = await register_and_login(
        client, email="split.p2@nexora.dev", phone="+919933001103", full_name="Split Friend 2"
    )
    await fund_wallet_instant(client, token=p1["access_token"], amount_minor=200_000)
    await fund_wallet_instant(client, token=p2["access_token"], amount_minor=200_000)

    # 1. Split uneven ₹1,000.01 (100001 paise) across 2 friends -> must conserve exact integer minor total
    split_resp = await client.post(
        "/api/v1/payment-requests/split",
        json={
            "participants": [{"identifier": p1["user"]["email"]}, {"identifier": p2["user"]["phone"]}],
            "total_amount_minor": 100_001,
            "currency": "INR",
            "description": "Goa Villa Dinner",
        },
        headers={**_hdr(host), "Idempotency-Key": str(uuid.uuid4())},
    )
    assert split_resp.status_code == 201
    reqs = split_resp.json()["requests"]
    assert len(reqs) == 2
    assert sum(r["amount_minor"] for r in reqs) == 100_001
    assert reqs[0]["split_group_id"] == reqs[1]["split_group_id"]

    # 2. Send reminder to friend 1
    rem = await client.post(
        f"/api/v1/payment-requests/{reqs[0]['id']}/remind",
        headers=_hdr(host),
    )
    assert rem.status_code == 200

    # 3. Payment methods default promotion & deletion
    m1 = (
        await client.post(
            "/api/v1/funding/payment-methods",
            json={"method_type": "BANK_ACCOUNT", "label": "HDFC Savings", "masked_identifier": "HDFC 1111"},
            headers=_hdr(host),
        )
    ).json()
    m2 = (
        await client.post(
            "/api/v1/funding/payment-methods",
            json={"method_type": "BANK_ACCOUNT", "label": "SBI Current", "masked_identifier": "SBI 2222", "make_default": True},
            headers=_hdr(host),
        )
    ).json()
    assert m2["is_default"] is True

    delete_def = await client.delete(f"/api/v1/funding/payment-methods/{m2['id']}", headers=_hdr(host))
    assert delete_def.status_code == 200

    methods_after = (await client.get("/api/v1/funding/payment-methods", headers=_hdr(host))).json()["items"]
    assert len(methods_after) == 1
    assert methods_after[0]["id"] == m1["id"]
    assert methods_after[0]["is_default"] is True


@pytest.mark.asyncio
async def test_budget_alerts_autopay_pause_and_delayed_sync_status(
    client: AsyncClient, prepare_database: None
):
    u1 = await register_and_login(
        client, email="budget.u1@nexora.dev", phone="+919944001101", full_name="Budget User"
    )
    u2 = await register_and_login(
        client, email="budget.u2@nexora.dev", phone="+919944001102", full_name="Budget Recip"
    )
    await fund_wallet_instant(client, token=u1["access_token"], amount_minor=500_000)

    # 1. Put ₹1,000 monthly TRANSFERS budget -> spend ₹850 (85% WARNING) -> spend ₹200 (105% EXCEEDED)
    b_res = await client.put(
        "/api/v1/analytics/budgets",
        json={"category": "TRANSFERS", "currency": "INR", "monthly_limit_minor": 100_000},
        headers=_hdr(u1),
    )
    assert b_res.status_code == 200
    budget_id = b_res.json()["id"]

    await client.post(
        "/api/v1/transfers",
        json={"recipient_email": u2["user"]["email"], "amount_minor": 85_000, "currency": "INR"},
        headers={**_hdr(u1), "Idempotency-Key": str(uuid.uuid4())},
    )
    await client.post(
        "/api/v1/transfers",
        json={"recipient_email": u2["user"]["email"], "amount_minor": 20_000, "currency": "INR"},
        headers={**_hdr(u1), "Idempotency-Key": str(uuid.uuid4())},
    )
    notes = (await client.get("/api/v1/notifications", headers=_hdr(u1))).json()["items"]
    titles = [n["title"] for n in notes]
    assert any("Budget Approaching Limit" in t for t in titles)
    assert any("Budget Exceeded" in t for t in titles)

    # Delete budget cleanly
    del_b = await client.delete(f"/api/v1/analytics/budgets/{budget_id}", headers=_hdr(u1))
    assert del_b.status_code == 200

    # 2. Autopay exceeding available balance pauses automatically after 3 consecutive failures
    poor_user = await register_and_login(
        client, email="autopay.low@nexora.dev", phone="+919944001103", full_name="Low Funds"
    )
    rp = await client.post(
        "/api/v1/recurring-payments",
        json={
            "recipient_identifier": u2["user"]["email"],
            "amount_minor": 50_000,
            "currency": "INR",
            "frequency": "DAILY",
            "start_immediately": True,
        },
        headers=_hdr(poor_user),
    )
    assert rp.status_code == 201
    # Trigger failures 2 and 3 explicitly after advancing next_run_at
    rp_id = uuid.UUID(rp.json()["id"])
    poor_uid = uuid.UUID(poor_user["user"]["id"])
    for _ in range(2):
        async with get_session_factory()() as s:
            await s.execute(
                update(RecurringPayment)
                .where(RecurringPayment.id == rp_id)
                .values(next_run_at=datetime.now(UTC))
            )
            await s.commit()
        await process_due_recurring_payments(user_id=poor_uid)

    sched_list = (await client.get("/api/v1/recurring-payments", headers=_hdr(poor_user))).json()["items"]
    assert sched_list[0]["consecutive_failures"] == 3
    assert sched_list[0]["status"] == "PAUSED"

    # 3. Delayed funding sync-status check settles smoothly once job delay elapses
    delayed = await client.post(
        "/api/v1/funding",
        json={"amount_minor": 40_000, "currency": "INR", "sim_mode": "DELAYED"},
        headers={**_hdr(poor_user), "Idempotency-Key": str(uuid.uuid4())},
    )
    assert delayed.status_code == 201
    assert delayed.json()["status"] == "PENDING"
    tx_id = delayed.json()["transaction_id"]
    await asyncio.sleep(1.7)
    synced = await client.post(f"/api/v1/transactions/{tx_id}/sync-status", headers=_hdr(poor_user))
    assert synced.status_code == 200
    assert synced.json()["status"] == "SUCCEEDED"
