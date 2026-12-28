"""End-to-end tests covering all complete-SRS functional & governance extensions (0010)."""

import json
import uuid
from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from nexora.core.database import get_session_factory
from nexora.core.enums import UserRole
from nexora.modules.outbox.heartbeats import record_worker_heartbeat
from nexora.modules.provider_sim.models import ProviderTransaction
from nexora.modules.risk.models import RiskAssessment
from nexora.modules.user.models import User
from tests.conftest import fund_wallet_instant, register_and_login


async def _promote_user_role(email: str, role: UserRole) -> None:
    factory = get_session_factory()
    async with factory() as db:
        u = (await db.execute(select(User).where(User.email == email))).scalar_one()
        u.role = role.value
        await db.commit()


async def _get_step_up_token(client: AsyncClient, token: str, password: str = "StrongPass@123") -> str:
    resp = await client.post(
        "/api/v1/auth/step-up",
        headers={"Authorization": f"Bearer {token}"},
        json={"password": password},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["step_up_token"]


@pytest.mark.asyncio
async def test_reject_float_and_allow_decimal_string_money_inputs(client: AsyncClient):
    """Ensure StrictMoneyMinor rejects binary floats/booleans while resolving decimal string amounts."""
    sender = await register_and_login(
        client, email="strict_sender@nexora.dev", phone="+919850000101", full_name="Strict Sender"
    )
    recv = await register_and_login(
        client, email="strict_recv@nexora.dev", phone="+919850000102", full_name="Strict Receiver"
    )

    # Reject float & boolean on /funding, /transfers, /withdrawals, /fx/quote
    bad_float = await client.post(
        "/api/v1/funding",
        headers={"Authorization": f"Bearer {sender['access_token']}", "Idempotency-Key": str(uuid.uuid4())},
        json={"amount_minor": 100.5, "currency": "INR"},
    )
    assert bad_float.status_code == 422

    bad_bool = await client.post(
        "/api/v1/transfers",
        headers={"Authorization": f"Bearer {sender['access_token']}", "Idempotency-Key": str(uuid.uuid4())},
        json={"recipient_email": recv["user"]["email"], "amount_minor": True, "currency": "INR"},
    )
    assert bad_bool.status_code == 422

    bad_fx = await client.post(
        "/api/v1/fx/quote",
        headers={"Authorization": f"Bearer {sender['access_token']}"},
        json={"source_currency": "INR", "target_currency": "USD", "gross_source_minor": 500.25},
    )
    assert bad_fx.status_code == 422

    # Allow exact decimal string inputs cleanly
    fund_ok = await client.post(
        "/api/v1/funding",
        headers={"Authorization": f"Bearer {sender['access_token']}", "Idempotency-Key": str(uuid.uuid4())},
        json={"amount": "250.50", "currency": "INR", "sim_mode": "SUCCESS"},
    )
    assert fund_ok.status_code == 201, fund_ok.text
    assert fund_ok.json()["amount_minor"] == 25050

    tr_ok = await client.post(
        "/api/v1/transfers",
        headers={"Authorization": f"Bearer {sender['access_token']}", "Idempotency-Key": str(uuid.uuid4())},
        json={"recipient_email": recv["user"]["email"], "amount": "100.25", "currency": "INR"},
    )
    assert tr_ok.status_code == 201, tr_ok.text
    assert tr_ok.json()["amount_minor"] == 10025


@pytest.mark.asyncio
async def test_wallet_review_status_blocks_outgoing_and_self_unfreeze(client: AsyncClient):
    """Wallets in REVIEW cannot transact or self-unfreeze, and write versioned RiskAssessments."""
    admin = await register_and_login(
        client, email="rev_admin@nexora.dev", phone="+919850000201", full_name="Review Admin"
    )
    await _promote_user_role("rev_admin@nexora.dev", UserRole.ADMIN)
    user = await register_and_login(
        client, email="rev_user@nexora.dev", phone="+919850000202", full_name="Review User"
    )
    peer = await register_and_login(
        client, email="rev_peer@nexora.dev", phone="+919850000203", full_name="Review Peer"
    )
    await fund_wallet_instant(client, token=user["access_token"], amount_minor=50_000)

    step_up = await _get_step_up_token(client, admin["access_token"])
    w_id = user["default_wallet_id"]
    upd = await client.post(
        f"/api/v1/admin/wallets/{w_id}/status",
        headers={"Authorization": f"Bearer {admin['access_token']}", "X-Step-Up-Token": step_up},
        json={"status": "REVIEW", "reason": "AML review hold"},
    )
    assert upd.status_code == 200, upd.text
    assert upd.json()["status"] == "REVIEW"

    # Owner cannot self-unfreeze a REVIEW wallet even with step-up
    cust_step_up = await _get_step_up_token(client, user["access_token"])
    unfreeze = await client.post(
        f"/api/v1/wallets/{w_id}/unfreeze",
        headers={"Authorization": f"Bearer {user['access_token']}", "X-Step-Up-Token": cust_step_up},
    )
    assert unfreeze.status_code == 403

    # Outgoing transfer blocked & RiskAssessment persisted with rule_version
    blocked = await client.post(
        "/api/v1/transfers",
        headers={"Authorization": f"Bearer {user['access_token']}", "Idempotency-Key": str(uuid.uuid4())},
        json={"recipient_email": peer["user"]["email"], "amount_minor": 5_000, "currency": "INR"},
    )
    assert blocked.status_code in (403, 422)

    factory = get_session_factory()
    async with factory() as db:
        ra = (
            await db.execute(
                select(RiskAssessment).where(RiskAssessment.wallet_id == uuid.UUID(w_id)).order_by(RiskAssessment.created_at.desc())
            )
        ).scalars().first()
        assert ra is not None
        assert ra.rule_version == "risk-v2"
        assert ra.limit_policy_version >= 1
        assert "WALLET_STATUS_REVIEW" in ra.reason_codes


@pytest.mark.asyncio
async def test_two_step_merchant_payment_intent_with_versioned_fee_and_cancel_release(client: AsyncClient):
    """Verify FeePolicy versioning + rollback, PaymentIntent authorize->capture->refund & cancel->release."""
    admin = await register_and_login(
        client, email="fee_admin@nexora.dev", phone="+919850000301", full_name="Fee Admin"
    )
    await _promote_user_role("fee_admin@nexora.dev", UserRole.ADMIN)
    merchant_user = await register_and_login(
        client, email="pi_merchant@nexora.dev", phone="+919850000302", full_name="PI Merchant"
    )
    payer = await register_and_login(
        client, email="pi_payer@nexora.dev", phone="+919850000303", full_name="PI Payer"
    )
    await fund_wallet_instant(client, token=payer["access_token"], amount_minor=300_000)

    admin_step = await _get_step_up_token(client, admin["access_token"])
    # Create FeePolicy v1 (200 bps = 2%), then v2 (50 bps), then rollback to v1
    fp1 = await client.post(
        "/api/v1/admin/fee-policies",
        headers={"Authorization": f"Bearer {admin['access_token']}", "X-Step-Up-Token": admin_step},
        json={"operation_type": "MERCHANT_PAYMENT", "currency": "INR", "flat_fee_minor": 0, "fee_bps": 200, "description": "Standard 2% rate"},
    )
    assert fp1.status_code == 201, fp1.text
    assert fp1.json()["policy_version"] == 1

    fp2 = await client.post(
        "/api/v1/admin/fee-policies",
        headers={"Authorization": f"Bearer {admin['access_token']}", "X-Step-Up-Token": admin_step},
        json={"operation_type": "MERCHANT_PAYMENT", "currency": "INR", "flat_fee_minor": 0, "fee_bps": 50, "description": "Promo 0.5%"},
    )
    assert fp2.status_code == 201
    assert fp2.json()["policy_version"] == 2

    rb = await client.post(
        "/api/v1/admin/fee-policies/rollback",
        headers={"Authorization": f"Bearer {admin['access_token']}", "X-Step-Up-Token": admin_step},
        json={"operation_type": "MERCHANT_PAYMENT", "currency": "INR", "target_version": 1, "reason": "Revert promo"},
    )
    assert rb.status_code == 200
    assert rb.json()["policy_version"] == 1
    assert rb.json()["is_active"] is True

    m_reg = await client.post(
        "/api/v1/merchants",
        headers={"Authorization": f"Bearer {merchant_user['access_token']}"},
        json={"business_name": "Cafe Intents", "currency": "INR"},
    )
    assert m_reg.status_code == 201
    merchant_id = m_reg.json()["id"]

    # Create Intent 1 (100_000 minor) -> Authorize -> Capture (with 2% fee = 2_000, net = 98_000)
    pi1 = await client.post(
        "/api/v1/payment-intents",
        headers={"Authorization": f"Bearer {merchant_user['access_token']}", "Idempotency-Key": str(uuid.uuid4())},
        json={"merchant_id": merchant_id, "amount_minor": 100_000, "currency": "INR", "order_reference": "ORD-101"},
    )
    assert pi1.status_code == 201, pi1.text
    pi1_id = pi1.json()["id"]

    auth1 = await client.post(
        f"/api/v1/payment-intents/{pi1_id}/authorize",
        headers={"Authorization": f"Bearer {payer['access_token']}", "Idempotency-Key": str(uuid.uuid4())},
        json={},
    )
    assert auth1.status_code == 200, auth1.text
    assert auth1.json()["status"] == "AUTHORIZED"

    # Check payer wallet shows 100_000 held, 200_000 available, ledger_balance_minor=300_000, as_of present
    w_resp = await client.get("/api/v1/wallets", headers={"Authorization": f"Bearer {payer['access_token']}"})
    w_data = w_resp.json()["items"][0]
    assert w_data["available_balance_minor"] == 200_000
    assert w_data["held_balance_minor"] == 100_000
    assert w_data["ledger_balance_minor"] == 300_000
    assert "as_of" in w_data

    cap1 = await client.post(
        f"/api/v1/payment-intents/{pi1_id}/capture",
        headers={"Authorization": f"Bearer {merchant_user['access_token']}", "Idempotency-Key": str(uuid.uuid4())},
    )
    assert cap1.status_code == 200, cap1.text
    cap_data = cap1.json()
    assert cap_data["status"] == "CAPTURED"
    assert cap_data["fee_minor"] == 2_000
    assert cap_data["fee_policy_version"] == 1
    capture_tx_id = cap_data["capture_transaction_id"]

    # Confirm captured TX can be refunded cleanly for net merchant credit (98_000)
    ref_ok = await client.post(
        "/api/v1/refunds",
        headers={"Authorization": f"Bearer {merchant_user['access_token']}", "Idempotency-Key": str(uuid.uuid4())},
        json={"original_transaction_id": capture_tx_id, "amount_minor": 98_000, "reason": "Full merchant refund"},
    )
    assert ref_ok.status_code == 201, ref_ok.text

    # Create Intent 2 -> Authorize -> Cancel -> Held balance restored cleanly
    pi2 = await client.post(
        "/api/v1/payment-intents",
        headers={"Authorization": f"Bearer {merchant_user['access_token']}", "Idempotency-Key": str(uuid.uuid4())},
        json={"merchant_id": merchant_id, "amount_minor": 50_000, "currency": "INR"},
    )
    pi2_id = pi2.json()["id"]
    await client.post(
        f"/api/v1/payment-intents/{pi2_id}/authorize",
        headers={"Authorization": f"Bearer {payer['access_token']}", "Idempotency-Key": str(uuid.uuid4())},
    )
    can2 = await client.post(
        f"/api/v1/payment-intents/{pi2_id}/cancel",
        headers={"Authorization": f"Bearer {payer['access_token']}", "Idempotency-Key": str(uuid.uuid4())},
        json={"reason": "Customer aborted checkout"},
    )
    assert can2.status_code == 200, can2.text
    assert can2.json()["status"] == "CANCELLED"

    w_after = (await client.get("/api/v1/wallets", headers={"Authorization": f"Bearer {payer['access_token']}"})).json()["items"][0]
    assert w_after["held_balance_minor"] == 0
    assert w_after["available_balance_minor"] == 298_000


@pytest.mark.asyncio
async def test_merchant_webhook_rotation_and_settlement_csv_export(client: AsyncClient):
    """Merchant webhook secret rotates securely (hash stored, secret returned once) and settlements export as CSV."""
    m_user = await register_and_login(
        client, email="m_csv@nexora.dev", phone="+919850000401", full_name="Merchant Owner"
    )
    payer = await register_and_login(
        client, email="m_payer@nexora.dev", phone="+919850000402", full_name="Store Payer"
    )
    await fund_wallet_instant(client, token=payer["access_token"], amount_minor=50_000)

    m_reg = await client.post(
        "/api/v1/merchants",
        headers={"Authorization": f"Bearer {m_user['access_token']}"},
        json={"business_name": "Bakery Reports", "currency": "INR"},
    )
    merchant_id = m_reg.json()["id"]

    rot1 = await client.post(
        f"/api/v1/merchants/{merchant_id}/webhook-secret/rotate",
        headers={"Authorization": f"Bearer {m_user['access_token']}"},
    )
    assert rot1.status_code == 200
    assert rot1.json()["webhook_key_version"] == 1
    assert rot1.json()["webhook_secret"].startswith("whsec_")

    rot2 = await client.post(
        f"/api/v1/merchants/{merchant_id}/webhook-secret/rotate",
        headers={"Authorization": f"Bearer {m_user['access_token']}"},
    )
    assert rot2.status_code == 200
    assert rot2.json()["webhook_key_version"] == 2
    assert rot2.json()["webhook_secret"] != rot1.json()["webhook_secret"]

    # Pay merchant & settle, then export CSV report
    await client.post(
        "/api/v1/merchant-payments",
        headers={"Authorization": f"Bearer {payer['access_token']}", "Idempotency-Key": str(uuid.uuid4())},
        json={"merchant_id": merchant_id, "amount_minor": 20_000, "currency": "INR"},
    )
    stl = await client.post(
        f"/api/v1/merchants/{merchant_id}/settlements",
        headers={"Authorization": f"Bearer {m_user['access_token']}", "Idempotency-Key": str(uuid.uuid4())},
        json={"amount_minor": 15_000},
    )
    assert stl.status_code == 201
    bank_ref = stl.json()["bank_reference"]

    csv_resp = await client.get(
        f"/api/v1/merchants/{merchant_id}/reports/settlements?format=csv",
        headers={"Authorization": f"Bearer {m_user['access_token']}"},
    )
    assert csv_resp.status_code == 200
    assert "text/csv" in csv_resp.headers["content-type"]
    assert bank_ref in csv_resp.text


@pytest.mark.asyncio
async def test_support_cases_and_internal_note_isolation(client: AsyncClient):
    """Customer support desk isolates staff internal notes from customer ticket views."""
    cust = await register_and_login(
        client, email="sup_cust@nexora.dev", phone="+919850000501", full_name="Support Customer"
    )
    agent = await register_and_login(
        client, email="sup_agent@nexora.dev", phone="+919850000502", full_name="Support Agent"
    )
    await _promote_user_role("sup_agent@nexora.dev", UserRole.SUPPORT_AGENT)

    c_resp = await client.post(
        "/api/v1/support/cases",
        headers={"Authorization": f"Bearer {cust['access_token']}"},
        json={
            "subject": "Transfer pending verification",
            "category": "TRANSFER_ISSUE",
            "priority": "HIGH",
            "description": "Please check my recent transfer delay.",
        },
    )
    assert c_resp.status_code == 201, c_resp.text
    case_id = c_resp.json()["id"]

    # Staff agent adds one INTERNAL note and one PUBLIC reply
    priv_note = await client.post(
        f"/api/v1/admin/support/cases/{case_id}/notes",
        headers={"Authorization": f"Bearer {agent['access_token']}"},
        json={"body": "INTERNAL_FRAUD_REVIEW_SECRET", "is_internal": True},
    )
    assert priv_note.status_code == 201

    pub_note = await client.post(
        f"/api/v1/admin/support/cases/{case_id}/notes",
        headers={"Authorization": f"Bearer {agent['access_token']}"},
        json={"body": "We are reviewing this and will update shortly.", "is_internal": False},
    )
    assert pub_note.status_code == 201

    # Customer GET must NEVER include the internal note; Admin GET includes both
    cust_view = await client.get(
        f"/api/v1/support/cases/{case_id}",
        headers={"Authorization": f"Bearer {cust['access_token']}"},
    )
    assert cust_view.status_code == 200
    cust_bodies = [n["body"] for n in cust_view.json()["notes"]]
    assert "We are reviewing this and will update shortly." in cust_bodies
    assert "INTERNAL_FRAUD_REVIEW_SECRET" not in cust_bodies

    admin_view = await client.get(
        f"/api/v1/admin/support/cases/{case_id}",
        headers={"Authorization": f"Bearer {agent['access_token']}"},
    )
    assert admin_view.status_code == 200
    assert "INTERNAL_FRAUD_REVIEW_SECRET" in [n["body"] for n in admin_view.json()["notes"]]


@pytest.mark.asyncio
async def test_support_agent_field_minimization_and_maker_checker_manual_adjustment(client: AsyncClient):
    """SUPPORT_AGENT sees masked PII without balances and is blocked from finance mutations; Maker-Checker executes MANUAL_ADJUSTMENT."""
    agent = await register_and_login(
        client, email="min_agent@nexora.dev", phone="+919850000601", full_name="Min Agent"
    )
    await _promote_user_role("min_agent@nexora.dev", UserRole.SUPPORT_AGENT)
    admin1 = await register_and_login(
        client, email="mc_adm1@nexora.dev", phone="+919850000602", full_name="Maker Admin"
    )
    await _promote_user_role("mc_adm1@nexora.dev", UserRole.ADMIN)
    admin2 = await register_and_login(
        client, email="mc_adm2@nexora.dev", phone="+919850000603", full_name="Checker Admin"
    )
    await _promote_user_role("mc_adm2@nexora.dev", UserRole.ADMIN)
    cust = await register_and_login(
        client, email="sensitive.customer@nexora.dev", phone="+919850000699", full_name="Sensitive Customer"
    )

    u_resp = await client.get(
        "/api/v1/admin/users?q=sensitive.customer",
        headers={"Authorization": f"Bearer {agent['access_token']}"},
    )
    assert u_resp.status_code == 200
    u_row = u_resp.json()["items"][0]
    assert u_row["email"] != "sensitive.customer@nexora.dev"
    assert "***" in u_row["email"]
    assert "***0699" == u_row["phone"]
    assert "available_balance_minor" not in u_row["wallets"][0]

    # SUPPORT_AGENT blocked from finance exports
    rep_forbidden = await client.get(
        "/api/v1/admin/reports/transactions",
        headers={"Authorization": f"Bearer {agent['access_token']}"},
    )
    assert rep_forbidden.status_code == 403

    # Maker-Checker MANUAL_ADJUSTMENT (credit 25_000 minor)
    step1 = await _get_step_up_token(client, admin1["access_token"])
    maker = await client.post(
        "/api/v1/admin/approvals",
        headers={"Authorization": f"Bearer {admin1['access_token']}", "X-Step-Up-Token": step1},
        json={
            "action": "MANUAL_ADJUSTMENT",
            "target_type": "WALLET",
            "target_id": cust["default_wallet_id"],
            "payload": {"direction": "CREDIT", "amount_minor": 25_000, "currency": "INR"},
            "reason": "Bank chargeback compensation credit",
        },
    )
    assert maker.status_code == 201, maker.text
    approval_id = maker.json()["id"]

    # Same maker cannot self-approve
    self_dec = await client.post(
        f"/api/v1/admin/approvals/{approval_id}/decide",
        headers={"Authorization": f"Bearer {admin1['access_token']}", "X-Step-Up-Token": step1},
        json={"decision": "APPROVE", "note": "Self approve attempt"},
    )
    assert self_dec.status_code == 403

    step2 = await _get_step_up_token(client, admin2["access_token"])
    checker = await client.post(
        f"/api/v1/admin/approvals/{approval_id}/decide",
        headers={"Authorization": f"Bearer {admin2['access_token']}", "X-Step-Up-Token": step2},
        json={"decision": "APPROVE", "note": "Verified documentation and approved"},
    )
    assert checker.status_code == 200, checker.text
    assert checker.json()["status"] == "EXECUTED"

    w_bal = await client.get(
        f"/api/v1/wallets/{cust['default_wallet_id']}/balance",
        headers={"Authorization": f"Bearer {cust['access_token']}"},
    )
    assert w_bal.json()["available_balance_minor"] == 25_000


@pytest.mark.asyncio
async def test_cursor_pagination_notification_prefs_checkpoints_workers_and_openapi(client: AsyncClient):
    """Verify cursor pagination, notification preferences, recon checkpoints/severity, worker heartbeats & OpenAPI sync."""
    admin = await register_and_login(
        client, email="ops_admin@nexora.dev", phone="+919850000701", full_name="Ops Admin"
    )
    await _promote_user_role("ops_admin@nexora.dev", UserRole.ADMIN)
    user = await register_and_login(
        client, email="ops_user@nexora.dev", phone="+919850000702", full_name="Ops User"
    )
    for amt in (1000, 2000, 3000):
        await fund_wallet_instant(client, token=user["access_token"], amount_minor=amt)

    # Cursor pagination walk (limit=2 -> 2 pages -> 3 unique IDs)
    p1 = await client.get("/api/v1/transactions?limit=2", headers={"Authorization": f"Bearer {user['access_token']}"})
    assert p1.status_code == 200
    b1 = p1.json()
    assert len(b1["items"]) == 2 and b1["has_more"] is True and b1["next_cursor"]

    p2 = await client.get(
        f"/api/v1/transactions?limit=2&cursor={b1['next_cursor']}",
        headers={"Authorization": f"Bearer {user['access_token']}"},
    )
    assert p2.status_code == 200
    b2 = p2.json()
    assert len(b2["items"]) == 1 and b2["has_more"] is False
    ids = {i["id"] for i in b1["items"]} | {i["id"] for i in b2["items"]}
    assert len(ids) == 3

    bad_cur = await client.get("/api/v1/transactions?cursor=not-valid-b64", headers={"Authorization": f"Bearer {user['access_token']}"})
    assert bad_cur.status_code == 422

    # Notification preferences GET & PUT persistence
    np_put = await client.put(
        "/api/v1/notifications/preferences",
        headers={"Authorization": f"Bearer {user['access_token']}"},
        json={"in_app_enabled": True, "email_enabled": True, "sms_enabled": False, "security_alerts_only": True},
    )
    assert np_put.status_code == 200
    np_get = await client.get("/api/v1/notifications/preferences", headers={"Authorization": f"Bearer {user['access_token']}"})
    assert np_get.json()["email_enabled"] is True and np_get.json()["security_alerts_only"] is True

    # Recon checkpoint & discrepancy severity + assign
    factory = get_session_factory()
    async with factory() as db:
        db.add(
            ProviderTransaction(
                provider_reference=f"ORPHAN-{uuid.uuid4().hex[:8]}",
                operation_type="FUNDING",
                amount_minor=45_000,
                currency="INR",
                sim_mode="SUCCESS",
                status="SUCCEEDED",
            )
        )
        await db.commit()

    step = await _get_step_up_token(client, admin["access_token"])
    rr = await client.post(
        "/api/v1/admin/reconciliation/run",
        headers={"Authorization": f"Bearer {admin['access_token']}", "X-Step-Up-Token": step},
    )
    assert rr.status_code == 200
    cp = await client.get("/api/v1/admin/reconciliation/checkpoints", headers={"Authorization": f"Bearer {admin['access_token']}"})
    assert cp.status_code == 200 and len(cp.json()["items"]) >= 1

    discs = await client.get("/api/v1/admin/reconciliation/discrepancies", headers={"Authorization": f"Bearer {admin['access_token']}"})
    disc_id = discs.json()["items"][0]["id"]
    assign = await client.patch(
        f"/api/v1/admin/reconciliation/discrepancies/{disc_id}/assign",
        headers={"Authorization": f"Bearer {admin['access_token']}", "X-Step-Up-Token": step},
        json={"assigned_to_user_id": admin["user"]["id"], "severity": "CRITICAL"},
    )
    assert assign.status_code == 200 and assign.json()["severity"] == "CRITICAL"

    # Worker Heartbeats & /health/workers
    await record_worker_heartbeat("test_recon_worker", status="HEALTHY", processed_delta=5, metadata={"mode": "test"})
    hw = await client.get("/health/workers")
    assert hw.status_code == 200
    assert any(w["worker_name"] == "test_recon_worker" and w["processed_count"] == 5 for w in hw.json()["workers"])

    # OpenAPI snapshot alignment
    repo_root = Path(__file__).resolve().parents[2]
    openapi_file = repo_root / "docs" / "api" / "openapi.json"
    assert openapi_file.exists()
    snapshot = json.loads(openapi_file.read_text(encoding="utf-8"))
    assert "/api/v1/payment-intents" in snapshot["paths"]
    assert "/api/v1/support/cases" in snapshot["paths"]
    assert "/health/workers" in snapshot["paths"]
