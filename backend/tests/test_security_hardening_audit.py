"""Comprehensive P0/P1/P2 audit verification & failure-drill regression suite."""

import asyncio
import time
import uuid
from datetime import UTC, datetime

import pyotp
import pytest
from httpx import AsyncClient
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import update

from nexora.core.config import Settings, get_settings
from nexora.core.database import get_session_factory
from nexora.core.exceptions import ConflictError
from nexora.core.rate_limit import rate_limiter
from nexora.modules.limits.models import TransactionLimit
from nexora.modules.outbox.worker import purge_expired_outbox_records
from nexora.modules.provider_sim.models import ProviderTransaction
from nexora.modules.reconciliation.models import ReconciliationDiscrepancy, ReconciliationRun
from nexora.modules.reconciliation.service import resolve_discrepancy, run_reconciliation
from nexora.modules.recurring.router import _advance_next_run
from nexora.modules.user.models import User
from nexora.modules.wallet.models import Wallet
from nexora.seed import seed_demo_data
from tests.conftest import fund_wallet_instant, register_and_login


def _hdr(reg: dict, extra: dict[str, str] | None = None) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {reg['access_token']}"}
    if extra:
        headers.update(extra)
    return headers


@pytest.mark.asyncio
async def test_settings_hardening_rejects_staging_placeholders():
    with pytest.raises(PydanticValidationError):
        Settings(
            app_env="staging",
            debug=False,
            enable_dev_otp_echo=False,
            jwt_secret_key="x" * 40,
            provider_webhook_secret="y" * 40,
            mfa_encryption_key="z" * 40,
            enable_provider_simulator=True,
        )


@pytest.mark.asyncio
async def test_production_funding_and_simulator_isolation(client: AsyncClient, monkeypatch: pytest.MonkeyPatch):
    u = await register_and_login(
        client, email="prod.funder@nexora.dev", phone="+919820001001", full_name="Prod Funder"
    )
    settings = get_settings()

    monkeypatch.setattr(settings, "app_env", "production")
    monkeypatch.setattr(settings, "enable_provider_simulator", None)
    monkeypatch.setattr(settings, "live_provider_configured", False)
    monkeypatch.setattr(settings, "require_verified_contact_for_payouts", True)

    assert settings.is_provider_simulator_enabled is False

    # Without live_provider_configured=True, production MUST fail closed on BOTH funding and withdrawal
    unconfigured_fund = await client.post(
        "/api/v1/funding",
        json={"amount_minor": 50_000, "currency": "INR", "method_type": "UPI_GATEWAY"},
        headers=_hdr(u, {"Idempotency-Key": str(uuid.uuid4())}),
    )
    assert unconfigured_fund.status_code == 403
    assert unconfigured_fund.json()["error"]["code"] == "LIVE_PROVIDER_NOT_CONFIGURED"

    unconfigured_wdr = await client.post(
        "/api/v1/withdrawals",
        json={"amount_minor": 5_000, "currency": "INR"},
        headers=_hdr(u, {"Idempotency-Key": str(uuid.uuid4())}),
    )
    assert unconfigured_wdr.status_code == 403
    assert unconfigured_wdr.json()["error"]["code"] == "LIVE_PROVIDER_NOT_CONFIGURED"

    # Once a live webhook provider is explicitly configured, simulator flags remain blocked cleanly
    monkeypatch.setattr(settings, "live_provider_configured", True)

    blocked_sim = await client.post(
        "/api/v1/funding",
        json={"amount_minor": 50_000, "currency": "INR", "method_type": "UPI_GATEWAY", "sim_mode": "FAIL"},
        headers=_hdr(u, {"Idempotency-Key": str(uuid.uuid4())}),
    )
    assert blocked_sim.status_code == 403
    assert blocked_sim.json()["error"]["code"] == "PROVIDER_SIMULATOR_DISABLED"

    # Default funding waits PENDING for signed provider webhook (balance stays 0!)
    pending_fund = await client.post(
        "/api/v1/funding",
        json={"amount_minor": 50_000, "currency": "INR", "method_type": "UPI_GATEWAY", "sim_mode": "SUCCESS"},
        headers=_hdr(u, {"Idempotency-Key": str(uuid.uuid4())}),
    )
    assert pending_fund.status_code == 201
    assert pending_fund.json()["status"] == "PENDING"
    assert pending_fund.json()["sim_mode"] == "WEBHOOK_ASYNC"

    wallets = (await client.get("/api/v1/wallets", headers=_hdr(u))).json()["items"]
    assert wallets[0]["available_balance_minor"] == 0

    # Per-tx funding limit enforced
    monkeypatch.setattr(settings, "max_funding_per_tx_minor", 10_000)
    cap_err = await client.post(
        "/api/v1/funding",
        json={"amount_minor": 20_000, "currency": "INR", "method_type": "UPI_GATEWAY"},
        headers=_hdr(u, {"Idempotency-Key": str(uuid.uuid4())}),
    )
    assert cap_err.status_code == 422
    assert cap_err.json()["error"]["code"] == "FUNDING_LIMIT_EXCEEDED"

    # Unverified contact blocked on live payout withdrawal
    unverified_wdr = await client.post(
        "/api/v1/withdrawals",
        json={"amount_minor": 5_000, "currency": "INR"},
        headers=_hdr(u, {"Idempotency-Key": str(uuid.uuid4())}),
    )
    assert unverified_wdr.status_code == 403
    assert unverified_wdr.json()["error"]["code"] == "CONTACT_VERIFICATION_REQUIRED"


@pytest.mark.asyncio
async def test_lookup_zero_pii_leak_and_wildcard_escape(client: AsyncClient):
    alice = await register_and_login(
        client, email="alice.lookup@nexora.dev", phone="+919820001011", full_name="Alice Lookup"
    )
    await register_and_login(
        client, email="bob.private@nexora.dev", phone="+919820001012", full_name="Bob Secret"
    )

    # LIKE wildcards must be escaped, never matching everyone
    wildcard = await client.get("/api/v1/users/lookup?q=%25%25", headers=_hdr(alice))
    assert wildcard.status_code == 200
    assert wildcard.json()["items"] == []

    match = await client.get("/api/v1/users/lookup?q=bob.private@nexora.dev", headers=_hdr(alice))
    assert match.status_code == 200
    items = match.json()["items"]
    assert len(items) == 1
    assert "email" not in items[0]
    assert "role" not in items[0]
    assert items[0]["masked_email"].startswith("bo")
    assert items[0]["masked_phone"].endswith("1012")


@pytest.mark.asyncio
async def test_mfa_overwrite_protection_totp_replay_and_recovery_codes(client: AsyncClient):
    u = await register_and_login(
        client, email="mfa.hard@nexora.dev", phone="+919820001021", full_name="MFA Hardened"
    )

    setup = await client.post("/api/v1/auth/mfa/setup", headers=_hdr(u))
    assert setup.status_code == 200
    secret1 = setup.json()["secret"]
    totp1 = pyotp.TOTP(secret1)

    now_ts = int(time.time())
    code_enable = totp1.at(now_ts)
    en = await client.post("/api/v1/auth/mfa/enable", json={"code": code_enable}, headers=_hdr(u))
    assert en.status_code == 200
    recovery_codes = en.json()["recovery_codes"]
    assert len(recovery_codes) == 8

    # Overwriting MFA secret without re-authentication must be refused
    hijack = await client.post("/api/v1/auth/mfa/setup", headers=_hdr(u))
    assert hijack.status_code == 403
    assert hijack.json()["error"]["code"] == "MFA_ALREADY_ENABLED"

    # Reusing the exact same TOTP code within the same 30s time step must be rejected
    replay_step = await client.post(
        "/api/v1/auth/step-up",
        json={"totp_code": code_enable},
        headers=_hdr(u),
    )
    assert replay_step.status_code == 401
    assert replay_step.json()["error"]["code"] == "TOTP_CODE_REPLAYED"

    # Single-use recovery code succeeds on step-up once and cannot be reused
    rec_step = await client.post(
        "/api/v1/auth/step-up",
        json={"recovery_code": recovery_codes[0]},
        headers=_hdr(u),
    )
    assert rec_step.status_code == 200
    assert "step_up_token" in rec_step.json()

    rec_reuse = await client.post(
        "/api/v1/auth/step-up",
        json={"recovery_code": recovery_codes[0]},
        headers=_hdr(u),
    )
    assert rec_reuse.status_code == 401

    # Fresh future TOTP allows re-setup safely
    fresh_code = totp1.at(now_ts + 30)
    re_setup = await client.post(
        "/api/v1/auth/mfa/setup",
        json={"current_totp_code": fresh_code},
        headers=_hdr(u),
    )
    assert re_setup.status_code == 200
    assert re_setup.json()["secret"] != secret1


@pytest.mark.asyncio
async def test_e164_phone_otp_attempts_and_kyc_auto_promotion(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
):
    bad_phone = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "badphone@nexora.dev",
            "phone": "not-a-phone",
            "full_name": "Bad Phone",
            "password": "StrongPass@123",
            "currency": "INR",
        },
    )
    assert bad_phone.status_code == 422

    reg = await register_and_login(
        client, email="kyc.user@nexora.dev", phone="+919820001031", full_name="KYC User"
    )
    email_otp = reg["dev_verification_otps"]["email_otp"]
    phone_otp = reg["dev_verification_otps"]["phone_otp"]

    # Wrong OTP codes lock out after 5 failed guesses
    for i in range(4):
        bad = await client.post(
            "/api/v1/auth/verify-otp",
            json={"channel": "email", "otp": f"00000{i}"},
            headers=_hdr(reg),
        )
        assert bad.status_code == 422
        assert bad.json()["error"]["code"] == "INVALID_OTP"

    exhausted = await client.post(
        "/api/v1/auth/verify-otp",
        json={"channel": "email", "otp": "000009"},
        headers=_hdr(reg),
    )
    assert exhausted.status_code == 422
    assert exhausted.json()["error"]["code"] == "OTP_MAX_ATTEMPTS_EXCEEDED"

    # Old OTP invalidated; resend provides fresh code
    _ = email_otp
    resent = await client.post("/api/v1/auth/resend-otp?channel=email", headers=_hdr(reg))
    assert resent.status_code == 200
    fresh_email_otp = resent.json()["dev_otp"]

    v1 = await client.post(
        "/api/v1/auth/verify-otp",
        json={"channel": "email", "otp": fresh_email_otp},
        headers=_hdr(reg),
    )
    assert v1.status_code == 200
    assert v1.json()["kyc_tier"] == "BASIC"

    v2 = await client.post(
        "/api/v1/auth/verify-otp",
        json={"channel": "phone", "otp": phone_otp},
        headers=_hdr(reg),
    )
    assert v2.status_code == 200
    assert v2.json()["kyc_tier"] == "VERIFIED"

    # Verify BASIC KYC tier daily ceiling in strict payout mode
    basic = await register_and_login(
        client, email="basic.tier@nexora.dev", phone="+919820001032", full_name="Basic Tier"
    )
    await fund_wallet_instant(client, token=basic["access_token"], amount_minor=5_000_000)
    settings = get_settings()
    monkeypatch.setattr(settings, "require_verified_contact_for_payouts", True)

    over_kyc = await client.post(
        "/api/v1/transfers",
        json={"recipient_email": "kyc.user@nexora.dev", "amount_minor": 1_500_000, "currency": "INR"},
        headers=_hdr(basic, {"Idempotency-Key": str(uuid.uuid4())}),
    )
    assert over_kyc.status_code == 403
    assert "KYC_DAILY_LIMIT_EXCEEDED" in over_kyc.json()["error"]["details"]["reason_codes"]


@pytest.mark.asyncio
async def test_admin_step_up_escalation_guard_and_maker_checker_dual_control(
    client: AsyncClient, prepare_database: None
):
    admin1 = await register_and_login(
        client, email="admin1.mc@nexora.dev", phone="+919820001041", full_name="Admin One"
    )
    admin2 = await register_and_login(
        client, email="admin2.mc@nexora.dev", phone="+919820001042", full_name="Admin Two"
    )
    sender = await register_and_login(
        client, email="mc.sender@nexora.dev", phone="+919820001043", full_name="MC Sender"
    )
    recip = await register_and_login(
        client, email="mc.recip@nexora.dev", phone="+919820001044", full_name="MC Recip"
    )

    async with get_session_factory()() as db:
        await db.execute(update(User).where(User.id == uuid.UUID(admin1["user"]["id"])).values(role="ADMIN"))
        await db.execute(update(User).where(User.id == uuid.UUID(admin2["user"]["id"])).values(role="ADMIN"))
        await db.commit()

    await fund_wallet_instant(client, token=sender["access_token"], amount_minor=100_000)
    tx_resp = await client.post(
        "/api/v1/transfers",
        json={"recipient_email": "mc.recip@nexora.dev", "amount_minor": 25_000, "currency": "INR"},
        headers=_hdr(sender, {"Idempotency-Key": str(uuid.uuid4())}),
    )
    assert tx_resp.status_code == 201
    tx_id = tx_resp.json()["transaction_id"]

    # Privileged admin write without X-Step-Up-Token returns 428
    no_step = await client.post(
        "/api/v1/admin/approvals",
        json={
            "action": "TRANSACTION_REVERSE",
            "target_type": "TRANSACTION",
            "target_id": tx_id,
            "reason": "Disputed merchant charge",
        },
        headers=_hdr(admin1),
    )
    assert no_step.status_code == 428
    assert no_step.json()["error"]["code"] == "ADMIN_STEP_UP_REQUIRED"

    step1 = (
        await client.post("/api/v1/auth/step-up", json={"password": "StrongPass@123"}, headers=_hdr(admin1))
    ).json()["step_up_token"]
    step2 = (
        await client.post("/api/v1/auth/step-up", json={"password": "StrongPass@123"}, headers=_hdr(admin2))
    ).json()["step_up_token"]

    # Regular ADMIN cannot escalate anyone or themselves to SUPER_ADMIN
    esc = await client.post(
        f"/api/v1/admin/users/{admin1['user']['id']}/role",
        json={"role": "SUPER_ADMIN", "reason": "Self escalation test"},
        headers=_hdr(admin1, {"X-Step-Up-Token": step1}),
    )
    assert esc.status_code == 403

    # Maker creates approval
    mk = await client.post(
        "/api/v1/admin/approvals",
        json={
            "action": "TRANSACTION_REVERSE",
            "target_type": "TRANSACTION",
            "target_id": tx_id,
            "reason": "Customer disputed debit",
        },
        headers=_hdr(admin1, {"X-Step-Up-Token": step1}),
    )
    assert mk.status_code == 201
    approval_id = mk.json()["id"]

    # Self-approval forbidden
    self_app = await client.post(
        f"/api/v1/admin/approvals/{approval_id}/decide",
        json={"decision": "APPROVE", "note": "Self approve attempt"},
        headers=_hdr(admin1, {"X-Step-Up-Token": step1}),
    )
    assert self_app.status_code == 403
    assert self_app.json()["error"]["code"] == "MAKER_CHECKER_SELF_APPROVAL_FORBIDDEN"

    # Independent Checker approves & executes atomic reversal
    chk = await client.post(
        f"/api/v1/admin/approvals/{approval_id}/decide",
        json={"decision": "APPROVE", "note": "Verified by second officer"},
        headers=_hdr(admin2, {"X-Step-Up-Token": step2}),
    )
    assert chk.status_code == 200
    assert chk.json()["status"] == "EXECUTED"

    # Replay decision rejected
    replay_chk = await client.post(
        f"/api/v1/admin/approvals/{approval_id}/decide",
        json={"decision": "APPROVE", "note": "Duplicate approval"},
        headers=_hdr(admin2, {"X-Step-Up-Token": step2}),
    )
    assert replay_chk.status_code == 409
    _ = recip


@pytest.mark.asyncio
async def test_explicit_frozen_by_and_observability_security_hardening(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch, prepare_database: None
):
    admin = await register_and_login(
        client, email="admin.frz@nexora.dev", phone="+919820001051", full_name="Admin Freeze"
    )
    user = await register_and_login(
        client, email="user.frz@nexora.dev", phone="+919820001052", full_name="User Freeze"
    )
    async with get_session_factory()() as db:
        await db.execute(update(User).where(User.id == uuid.UUID(admin["user"]["id"])).values(role="ADMIN"))
        await db.commit()

    step_admin = (
        await client.post("/api/v1/auth/step-up", json={"password": "StrongPass@123"}, headers=_hdr(admin))
    ).json()["step_up_token"]
    step_user = (
        await client.post("/api/v1/auth/step-up", json={"password": "StrongPass@123"}, headers=_hdr(user))
    ).json()["step_up_token"]

    wallets = (await client.get("/api/v1/wallets", headers=_hdr(user))).json()["items"]
    wid = wallets[0]["id"]

    # Freeze by admin with neutral compliance wording (no word "Admin" in reason!)
    frz = await client.post(
        f"/api/v1/admin/wallets/{wid}/status",
        json={"status": "FROZEN", "reason": "AML transaction review hold"},
        headers=_hdr(admin, {"X-Step-Up-Token": step_admin}),
    )
    assert frz.status_code == 200
    async with get_session_factory()() as db:
        w_row = await db.get(Wallet, uuid.UUID(wid))
        assert w_row is not None and w_row.frozen_by == "ADMIN"

    # Owner cannot lift an ADMIN freeze even with step-up token
    owner_unfreeze = await client.post(
        f"/api/v1/wallets/{wid}/unfreeze",
        headers=_hdr(user, {"X-Step-Up-Token": step_user}),
    )
    assert owner_unfreeze.status_code == 403
    assert owner_unfreeze.json()["error"]["code"] == "ADMIN_UNFREEZE_REQUIRED"

    # Prometheus metrics token guard + unmatched route label safety
    settings = get_settings()
    monkeypatch.setattr(settings, "metrics_token", "super-secret-scrape-token-32-chars")
    assert (await client.get("/metrics")).status_code == 403

    await client.get("/api/v1/random-404-scanner-probe-xyz-99999")
    m_ok = await client.get("/metrics", headers={"Authorization": "Bearer super-secret-scrape-token-32-chars"})
    assert m_ok.status_code == 200
    assert "random-404-scanner-probe-xyz-99999" not in m_ok.text


@pytest.mark.asyncio
async def test_business_tz_limits_repeatable_read_recon_and_recurring_calendar(
    client: AsyncClient, prepare_database: None
):
    # Calendar month advance clamps Jan 31 -> Feb 28 instead of drifting to March 2
    jan31 = datetime(2026, 1, 31, 9, 30, tzinfo=UTC)
    assert _advance_next_run(jan31, "MONTHLY") == datetime(2026, 2, 28, 9, 30, tzinfo=UTC)

    sender = await register_and_login(
        client, email="tz.sender@nexora.dev", phone="+919820001061", full_name="TZ Sender"
    )
    await register_and_login(
        client, email="tz.recip@nexora.dev", phone="+919820001062", full_name="TZ Recip"
    )
    await fund_wallet_instant(client, token=sender["access_token"], amount_minor=100_000)

    r = await client.post(
        "/api/v1/transfers",
        json={"recipient_email": "tz.recip@nexora.dev", "amount_minor": 15_000, "currency": "INR"},
        headers=_hdr(sender, {"Idempotency-Key": str(uuid.uuid4())}),
    )
    assert r.status_code == 201

    wallets = (await client.get("/api/v1/wallets", headers=_hdr(sender))).json()["items"]
    wid = uuid.UUID(wallets[0]["id"])
    async with get_session_factory()() as db:
        lim = await db.get(TransactionLimit, wid)
        assert lim is not None
        assert lim.daily_spent_minor == 15_000
        assert lim.monthly_spent_minor == 15_000
        assert lim.usage_day_key is not None
        assert lim.usage_month_key is not None

        run = await run_reconciliation(db, triggered_by_user_id=None, window_hours=24)
        await db.commit()
        assert run["status"] == "COMPLETED"
        assert run["ledger_integrity"]["is_healthy"] is True

    purged = await purge_expired_outbox_records(retention_days=30)
    assert purged >= 0
    _ = rate_limiter


@pytest.mark.asyncio
async def test_funding_idempotency_replay_before_cap_and_currency_mismatch(client: AsyncClient):
    u = await register_and_login(
        client, email="fund.cap.replay@nexora.dev", phone="+919820001071", full_name="Cap Replay"
    )
    usd_w = await client.post(
        "/api/v1/wallets",
        json={"currency": "USD", "label": "USD Vault"},
        headers=_hdr(u),
    )
    assert usd_w.status_code == 201
    usd_wid = usd_w.json()["id"]

    # Wallet-currency mismatch caught early on BOTH funding and withdrawal
    bad_fund = await client.post(
        "/api/v1/funding",
        json={"wallet_id": usd_wid, "amount_minor": 5_000, "currency": "INR", "method_type": "BANK_ACCOUNT"},
        headers=_hdr(u, {"Idempotency-Key": str(uuid.uuid4())}),
    )
    assert bad_fund.status_code == 422
    assert bad_fund.json()["error"]["code"] == "WALLET_CURRENCY_MISMATCH"

    bad_wdr = await client.post(
        "/api/v1/withdrawals",
        json={"wallet_id": usd_wid, "amount_minor": 5_000, "currency": "INR"},
        headers=_hdr(u, {"Idempotency-Key": str(uuid.uuid4())}),
    )
    assert bad_wdr.status_code == 422
    assert bad_wdr.json()["error"]["code"] == "WALLET_CURRENCY_MISMATCH"

    # Simulated payment method explicitly exposes SIMULATED verification_status
    pm = await client.post(
        "/api/v1/funding/payment-methods",
        json={"method_type": "BANK_ACCOUNT", "label": "Demo Bank", "masked_identifier": "DEMO-1111"},
        headers=_hdr(u),
    )
    assert pm.status_code == 201
    assert pm.json()["verification_status"] == "SIMULATED"

    # Fill daily BASIC KYC funding cap (250,000 * 100 = 25,000,000 minor) with one idempotent request
    cap_key = str(uuid.uuid4())
    f1 = await client.post(
        "/api/v1/funding",
        json={"amount_minor": 25_000_000, "currency": "INR", "method_type": "BANK_ACCOUNT"},
        headers=_hdr(u, {"Idempotency-Key": cap_key}),
    )
    assert f1.status_code == 201

    # Retrying exact same Idempotency-Key after cap reached MUST return cached replay cleanly
    f_replay = await client.post(
        "/api/v1/funding",
        json={"amount_minor": 25_000_000, "currency": "INR", "method_type": "BANK_ACCOUNT"},
        headers=_hdr(u, {"Idempotency-Key": cap_key}),
    )
    assert f_replay.status_code in (200, 201)
    assert f_replay.json()["idempotent_replay"] is True
    assert f_replay.json()["transaction_id"] == f1.json()["transaction_id"]


@pytest.mark.asyncio
async def test_payment_request_race_idempotency_and_accept_replay(client: AsyncClient):
    req_u = await register_and_login(
        client, email="pr.req@nexora.dev", phone="+919820001081", full_name="PR Requester"
    )
    payer = await register_and_login(
        client, email="pr.pay@nexora.dev", phone="+919820001082", full_name="PR Payer"
    )
    await fund_wallet_instant(client, token=payer["access_token"], amount_minor=100_000)

    # Idempotent payment request creation & replay
    ckey = str(uuid.uuid4())
    c1 = await client.post(
        "/api/v1/payment-requests",
        json={"payer_email": "pr.pay@nexora.dev", "amount_minor": 10_000, "currency": "INR"},
        headers=_hdr(req_u, {"Idempotency-Key": ckey}),
    )
    assert c1.status_code == 201
    c2 = await client.post(
        "/api/v1/payment-requests",
        json={"payer_email": "pr.pay@nexora.dev", "amount_minor": 10_000, "currency": "INR"},
        headers=_hdr(req_u, {"Idempotency-Key": ckey}),
    )
    assert c2.json()["idempotent_replay"] is True
    assert c2.json()["id"] == c1.json()["id"]

    # Accept + replay after ACCEPTED status succeeds via HTTP idempotency
    pr_id = c1.json()["id"]
    akey = str(uuid.uuid4())
    a1 = await client.post(
        f"/api/v1/payment-requests/{pr_id}/accept",
        headers=_hdr(payer, {"Idempotency-Key": akey}),
    )
    assert a1.status_code == 200 and a1.json()["status"] == "ACCEPTED"
    a_replay = await client.post(
        f"/api/v1/payment-requests/{pr_id}/accept",
        headers=_hdr(payer, {"Idempotency-Key": akey}),
    )
    assert a_replay.status_code == 200 and a_replay.json()["idempotent_replay"] is True

    # Concurrent accept vs cancel serialize cleanly: strictly 1 succeeds, 1 returns 409
    c3 = await client.post(
        "/api/v1/payment-requests",
        json={"payer_email": "pr.pay@nexora.dev", "amount_minor": 5_000, "currency": "INR"},
        headers=_hdr(req_u, {"Idempotency-Key": str(uuid.uuid4())}),
    )
    pr2_id = c3.json()["id"]
    res_accept, res_cancel = await asyncio.gather(
        client.post(f"/api/v1/payment-requests/{pr2_id}/accept", headers=_hdr(payer, {"Idempotency-Key": str(uuid.uuid4())})),
        client.post(f"/api/v1/payment-requests/{pr2_id}/cancel", headers=_hdr(req_u)),
    )
    codes = sorted([res_accept.status_code, res_cancel.status_code])
    assert codes == [200, 409]


@pytest.mark.asyncio
async def test_multi_wallet_user_kyc_ceiling_and_prod_seed_guard(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
):
    u = await register_and_login(
        client, email="multi.kyc@nexora.dev", phone="+919820001091", full_name="Multi KYC"
    )
    await register_and_login(
        client, email="multi.recip@nexora.dev", phone="+919820001092", full_name="Multi Recip"
    )
    w2_res = await client.post(
        "/api/v1/wallets",
        json={"currency": "INR", "label": "Secondary INR"},
        headers=_hdr(u),
    )
    assert w2_res.status_code == 201
    w1_id = u["default_wallet_id"]
    w2_id = w2_res.json()["id"]

    await fund_wallet_instant(client, token=u["access_token"], amount_minor=1_500_000, wallet_id=w1_id)
    await fund_wallet_instant(client, token=u["access_token"], amount_minor=1_500_000, wallet_id=w2_id)

    settings = get_settings()
    monkeypatch.setattr(settings, "require_verified_contact_for_payouts", True)

    # Spend ₹6,000 from Wallet 1 -> allowed under ₹10,000 BASIC user KYC daily cap
    t1 = await client.post(
        "/api/v1/transfers",
        json={
            "recipient_email": "multi.recip@nexora.dev",
            "source_wallet_id": w1_id,
            "amount_minor": 600_000,
            "currency": "INR",
        },
        headers=_hdr(u, {"Idempotency-Key": str(uuid.uuid4())}),
    )
    assert t1.status_code == 201

    # Spend ₹5,000 from SECOND INR Wallet -> cumulative user INR spend ₹11,000 > ₹10,000 KYC cap!
    t2 = await client.post(
        "/api/v1/transfers",
        json={
            "recipient_email": "multi.recip@nexora.dev",
            "source_wallet_id": w2_id,
            "amount_minor": 500_000,
            "currency": "INR",
        },
        headers=_hdr(u, {"Idempotency-Key": str(uuid.uuid4())}),
    )
    assert t2.status_code == 403
    assert "KYC_DAILY_LIMIT_EXCEEDED" in t2.json()["error"]["details"]["reason_codes"]

    # Production seed safeguard raises cleanly
    monkeypatch.setattr(settings, "app_env", "production")
    with pytest.raises(RuntimeError, match="Refusing to seed"):
        await seed_demo_data()


@pytest.mark.asyncio
async def test_reconciliation_shared_evidence_validation_and_ready_probe(
    client: AsyncClient, prepare_database: None
):
    ready = await client.get("/health/ready")
    assert ready.status_code == 200
    body = ready.json()
    assert body["database"] == "connected"
    assert "kafka_enabled" in body and "worker_mode" in body and "provider_mode" in body

    u = await register_and_login(
        client, email="recon.evid@nexora.dev", phone="+919820001095", full_name="Recon Evidence"
    )
    f = await client.post(
        "/api/v1/funding",
        json={"amount_minor": 50_000, "currency": "INR", "method_type": "BANK_ACCOUNT", "sim_mode": "TIMEOUT"},
        headers=_hdr(u, {"Idempotency-Key": str(uuid.uuid4())}),
    )
    assert f.status_code == 201
    tx_id = uuid.UUID(f.json()["transaction_id"])
    pref = f.json()["provider_reference"]

    async with get_session_factory()() as db:
        await db.execute(
            update(ProviderTransaction)
            .where(ProviderTransaction.provider_reference == pref)
            .values(operation_type="WITHDRAWAL", status="SUCCEEDED")
        )
        run = ReconciliationRun(status="COMPLETED")
        db.add(run)
        await db.flush()
        disc = ReconciliationDiscrepancy(
            run_id=run.id,
            provider_reference=pref,
            internal_transaction_id=tx_id,
            discrepancy_type="STATUS_MISMATCH",
            provider_status="SUCCEEDED",
            internal_status="UNKNOWN",
            provider_amount_minor=50_000,
            internal_amount_minor=50_000,
            currency="INR",
        )
        db.add(disc)
        await db.flush()
        with pytest.raises(ConflictError) as exc_info:
            await resolve_discrepancy(
                db,
                discrepancy_id=disc.id,
                action="RECOVER",
                note="Attempt mismatched operation recovery",
                actor_user_id=uuid.UUID(u["user"]["id"]),
                actor_role="ADMIN",
            )
        assert exc_info.value.code == "PROVIDER_OPERATION_MISMATCH"
        await db.rollback()
