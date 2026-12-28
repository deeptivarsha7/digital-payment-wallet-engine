"""End-to-end tests covering SRS v2.0 completeness (webhook key rotation, RBAC, Maker-Checker, contracts, outbox)."""

import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from nexora.core.config import get_settings
from nexora.core.database import get_session_factory
from nexora.core.enums import UserRole
from nexora.core.metrics import OUTBOX_OLDEST_PENDING_AGE_SECONDS
from nexora.modules.outbox.worker import ClaimedOutboxEvent, build_outbox_kafka_envelope, flush_outbox_batch
from nexora.modules.provider_sim.service import build_signed_webhook
from nexora.modules.reconciliation.service import run_reconciliation
from nexora.modules.user.models import User
from tests.conftest import fund_wallet_instant, register_and_login


async def _set_role(email: str, role: UserRole) -> None:
    factory = get_session_factory()
    async with factory() as db:
        u = (await db.execute(select(User).where(User.email == email))).scalar_one()
        u.role = role.value
        await db.commit()


async def _step_up(client: AsyncClient, token: str, password: str = "StrongPass@123") -> str:
    resp = await client.post(
        "/api/v1/auth/step-up",
        headers={"Authorization": f"Bearer {token}"},
        json={"password": password},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["step_up_token"]


@pytest.mark.asyncio
async def test_webhook_active_and_previous_secret_rotation(client: AsyncClient):
    """Ensure webhook verification accepts both active and previous rotated secrets with key-slot telemetry."""
    user = await register_and_login(
        client, email="wh_rot_user@nexora.dev", phone="+919860000101", full_name="Webhook Rot"
    )
    settings = get_settings()
    orig_secret = settings.provider_webhook_secret
    orig_prev = settings.provider_webhook_previous_secret
    old_secret = "old-provider-webhook-secret-value-for-rotation-test-01"
    new_secret = "new-provider-webhook-secret-value-for-rotation-test-02"

    try:
        # 1. Initiate delayed funding transactions while webhook secrets rotate
        f1 = await client.post(
            "/api/v1/funding",
            headers={"Authorization": f"Bearer {user['access_token']}", "Idempotency-Key": str(uuid.uuid4())},
            json={"amount_minor": 10000, "currency": "INR", "sim_mode": "DELAYED"},
        )
        assert f1.status_code == 201, f1.text
        f2 = await client.post(
            "/api/v1/funding",
            headers={"Authorization": f"Bearer {user['access_token']}", "Idempotency-Key": str(uuid.uuid4())},
            json={"amount_minor": 15000, "currency": "INR", "sim_mode": "DELAYED"},
        )
        assert f2.status_code == 201, f2.text

        # Configure active + previous rotated secret window
        settings.provider_webhook_previous_secret = old_secret
        settings.provider_webhook_secret = new_secret

        # 2. Deliver webhook signed by PREVIOUS secret -> succeeds with key_slot=PREVIOUS
        from nexora.core.security import sign_webhook_payload

        ts = str(int(datetime.now(UTC).timestamp()))
        payload_1 = json.dumps(
            {
                "provider_event_id": f"evt-prev-{uuid.uuid4().hex[:8]}",
                "provider_reference": f1.json()["provider_reference"],
                "event_type": "FUNDING_SUCCEEDED",
                "operation_type": "FUNDING",
                "amount_minor": 10000,
                "currency": "INR",
                "status": "SUCCEEDED",
            },
            separators=(",", ":"),
        ).encode("utf-8")
        sig_prev = sign_webhook_payload(payload_1, ts, secret=old_secret)
        w1 = await client.post(
            "/api/v1/webhooks/provider",
            content=payload_1,
            headers={
                "Content-Type": "application/json",
                "X-Nexora-Timestamp": ts,
                "X-Nexora-Signature": sig_prev,
            },
        )
        assert w1.status_code == 200, w1.text
        assert w1.json()["status"] == "PROCESSED"
        assert w1.json()["key_slot"] == "PREVIOUS"

        # 3. Deliver webhook signed by new PRIMARY secret -> succeeds with key_slot=PRIMARY
        payload_2 = json.dumps(
            {
                "provider_event_id": f"evt-prim-{uuid.uuid4().hex[:8]}",
                "provider_reference": f2.json()["provider_reference"],
                "event_type": "FUNDING_SUCCEEDED",
                "operation_type": "FUNDING",
                "amount_minor": 15000,
                "currency": "INR",
                "status": "SUCCEEDED",
            },
            separators=(",", ":"),
        ).encode("utf-8")
        sig_new = sign_webhook_payload(payload_2, ts, secret=new_secret)
        w2 = await client.post(
            "/api/v1/webhooks/provider",
            content=payload_2,
            headers={
                "Content-Type": "application/json",
                "X-Nexora-Timestamp": ts,
                "X-Nexora-Signature": sig_new,
            },
        )
        assert w2.status_code == 200, w2.text
        assert w2.json()["status"] == "PROCESSED"
        assert w2.json()["key_slot"] == "PRIMARY"

        # 4. Unknown secret fails with 401
        raw_bad, bad_hdrs = build_signed_webhook(
            provider_event_id="evt-bad-sig-01",
            provider_reference=f1.json()["provider_reference"],
            event_type="FUNDING_SUCCEEDED",
            operation_type="FUNDING",
            amount_minor=10000,
            currency="INR",
            status="SUCCEEDED",
        )
        # Re-sign using unrelated secret
        bad_sig = sign_webhook_payload(raw_bad, bad_hdrs["X-Nexora-Timestamp"], secret="wrong-secret-0000")
        w_bad = await client.post(
            "/api/v1/webhooks/provider",
            content=raw_bad,
            headers={
                "Content-Type": "application/json",
                "X-Nexora-Timestamp": bad_hdrs["X-Nexora-Timestamp"],
                "X-Nexora-Signature": bad_sig,
            },
        )
        assert w_bad.status_code == 401
    finally:
        settings.provider_webhook_secret = orig_secret
        settings.provider_webhook_previous_secret = orig_prev


@pytest.mark.asyncio
async def test_maker_checker_v2_actions_roles_and_dual_actor_audit(client: AsyncClient):
    """Verify RISK_OFFICER/APPROVER boundaries, HIGH_VALUE_REFUND, PROVIDER_SECRET_ROTATE & dual-actor audit."""
    await register_and_login(
        client, email="v2_maker@nexora.dev", phone="+919860000201", full_name="Maker Admin"
    )
    await register_and_login(
        client, email="v2_approver@nexora.dev", phone="+919860000202", full_name="Checker Approver"
    )
    await register_and_login(
        client, email="v2_risk@nexora.dev", phone="+919860000203", full_name="Risk Officer"
    )
    payer = await register_and_login(
        client, email="v2_payer@nexora.dev", phone="+919860000204", full_name="Payer User"
    )
    await register_and_login(
        client, email="v2_payee@nexora.dev", phone="+919860000205", full_name="Payee User"
    )
    await _set_role("v2_maker@nexora.dev", UserRole.ADMIN)
    await _set_role("v2_approver@nexora.dev", UserRole.APPROVER)
    await _set_role("v2_risk@nexora.dev", UserRole.RISK_OFFICER)

    # Re-login to refresh JWT role claims
    m_res = await client.post("/api/v1/auth/login", json={"email": "v2_maker@nexora.dev", "password": "StrongPass@123"})
    a_res = await client.post("/api/v1/auth/login", json={"email": "v2_approver@nexora.dev", "password": "StrongPass@123"})
    r_res = await client.post("/api/v1/auth/login", json={"email": "v2_risk@nexora.dev", "password": "StrongPass@123"})
    assert m_res.status_code == 200 and a_res.status_code == 200 and r_res.status_code == 200
    maker, approver, risk = m_res.json(), a_res.json(), r_res.json()

    await fund_wallet_instant(client, token=payer["access_token"], amount_minor=50000)
    tr = await client.post(
        "/api/v1/transfers",
        headers={"Authorization": f"Bearer {payer['access_token']}", "Idempotency-Key": str(uuid.uuid4())},
        json={"recipient_email": "v2_payee@nexora.dev", "amount_minor": 20000, "currency": "INR"},
    )
    assert tr.status_code == 201, tr.text
    tx_id = tr.json()["transaction_id"]

    # Negative RBAC matrix checks
    risk_su = await _step_up(client, risk["access_token"])
    approver_su = await _step_up(client, approver["access_token"])
    maker_su = await _step_up(client, maker["access_token"])

    # RISK_OFFICER can freeze wallet via compliance review, cannot directly unfreeze to ACTIVE or change roles or refund
    freeze_ok = await client.post(
        f"/api/v1/admin/wallets/{payer['default_wallet_id']}/status",
        headers={"Authorization": f"Bearer {risk['access_token']}", "X-Step-Up-Token": risk_su},
        json={"status": "FROZEN", "reason": "Suspicious activity freeze by risk team"},
    )
    assert freeze_ok.status_code == 200, freeze_ok.text

    unfreeze_denied = await client.post(
        f"/api/v1/admin/wallets/{payer['default_wallet_id']}/status",
        headers={"Authorization": f"Bearer {risk['access_token']}", "X-Step-Up-Token": risk_su},
        json={"status": "ACTIVE", "reason": "Risk officer direct unfreeze attempt"},
    )
    assert unfreeze_denied.status_code == 403

    role_denied_risk = await client.post(
        f"/api/v1/admin/users/{payer['user']['id']}/role",
        headers={"Authorization": f"Bearer {risk['access_token']}", "X-Step-Up-Token": risk_su},
        json={"role": "ADMIN", "reason": "Privilege escalation test"},
    )
    assert role_denied_risk.status_code == 403

    role_denied_approver = await client.post(
        f"/api/v1/admin/users/{payer['user']['id']}/role",
        headers={"Authorization": f"Bearer {approver['access_token']}", "X-Step-Up-Token": approver_su},
        json={"role": "ADMIN", "reason": "Privilege escalation test"},
    )
    assert role_denied_approver.status_code == 403

    direct_refund_denied_approver = await client.post(
        "/api/v1/refunds",
        headers={"Authorization": f"Bearer {approver['access_token']}", "Idempotency-Key": str(uuid.uuid4())},
        json={"original_transaction_id": tx_id, "amount_minor": 5000, "reason": "Direct refund test"},
    )
    assert direct_refund_denied_approver.status_code == 403

    # Dual-control HIGH_VALUE_REFUND submitted by Maker, blocked from self-approval, executed by APPROVER
    hvr_req = await client.post(
        "/api/v1/admin/approvals",
        headers={"Authorization": f"Bearer {maker['access_token']}", "X-Step-Up-Token": maker_su},
        json={
            "action": "HIGH_VALUE_REFUND",
            "target_type": "TRANSACTION",
            "target_id": tx_id,
            "payload": {"amount_minor": 12000},
            "reason": "High-value verified customer dispute refund",
        },
    )
    assert hvr_req.status_code == 201, hvr_req.text
    approval_id = hvr_req.json()["id"]

    self_approve = await client.post(
        f"/api/v1/admin/approvals/{approval_id}/decide",
        headers={"Authorization": f"Bearer {maker['access_token']}", "X-Step-Up-Token": maker_su},
        json={"decision": "APPROVE", "note": "Self approve attempt"},
    )
    assert self_approve.status_code == 403

    checker_exec = await client.post(
        f"/api/v1/admin/approvals/{approval_id}/decide",
        headers={"Authorization": f"Bearer {approver['access_token']}", "X-Step-Up-Token": approver_su},
        json={"decision": "APPROVE", "note": "Verified documentation and approved"},
    )
    assert checker_exec.status_code == 200, checker_exec.text
    dec_body = checker_exec.json()
    assert dec_body["status"] == "EXECUTED"
    assert dec_body["maker_user_id"] == maker["user"]["id"]
    assert dec_body["checker_user_id"] == approver["user"]["id"]
    assert dec_body["result"]["amount_minor"] == 12000
    assert dec_body["result"]["original_transaction_status"] == "PARTIALLY_REFUNDED"

    # Confirm AuditLog captures both maker_user_id and checker_user_id + correlation_id
    audits = await client.get(
        "/api/v1/admin/audit-logs?action=ADMIN_APPROVAL_EXECUTED",
        headers={"Authorization": f"Bearer {maker['access_token']}", "X-Request-ID": "req-mc-audit-001"},
    )
    assert audits.status_code == 200
    match = next(a for a in audits.json()["items"] if a["target_id"] == approval_id)
    assert match["new_state"]["maker_user_id"] == maker["user"]["id"]
    assert match["new_state"]["checker_user_id"] == approver["user"]["id"]
    assert "requested_at" in match["new_state"] and "decided_at" in match["new_state"]
    assert match["new_state"]["correlation_id"]

    # Dual-control PROVIDER_SECRET_ROTATE
    settings = get_settings()
    orig_sec = settings.provider_webhook_secret
    orig_prev = settings.provider_webhook_previous_secret
    try:
        rot_secret = "dual-control-rotated-provider-webhook-secret-999"
        rot_req = await client.post(
            "/api/v1/admin/approvals",
            headers={"Authorization": f"Bearer {maker['access_token']}", "X-Step-Up-Token": maker_su},
            json={
                "action": "PROVIDER_SECRET_ROTATE",
                "target_type": "SYSTEM",
                "target_id": "provider-webhook-secret",
                "payload": {"new_secret": rot_secret},
                "reason": "Scheduled 90-day provider webhook secret rotation",
            },
        )
        assert rot_req.status_code == 201, rot_req.text
        rot_exec = await client.post(
            f"/api/v1/admin/approvals/{rot_req.json()['id']}/decide",
            headers={"Authorization": f"Bearer {approver['access_token']}", "X-Step-Up-Token": approver_su},
            json={"decision": "APPROVE", "note": "Dual control key rotation signed off"},
        )
        assert rot_exec.status_code == 200, rot_exec.text
        assert rot_exec.json()["result"]["rotated"] is True
        assert rot_exec.json()["result"]["dual_window_active"] is True
        assert rot_secret not in json.dumps(rot_exec.json())
        assert settings.provider_webhook_secret == rot_secret
        assert settings.provider_webhook_previous_secret == orig_sec
    finally:
        settings.provider_webhook_secret = orig_sec
        settings.provider_webhook_previous_secret = orig_prev


@pytest.mark.asyncio
async def test_srs_v2_contracts_withdrawal_cancel_and_dispute_evidence(client: AsyncClient):
    """Test /funding-intents/{id}, /withdrawals/{id}/cancel, bill-splits, /payments/{id}/refunds & dispute evidence."""
    alice = await register_and_login(
        client, email="v2_alice@nexora.dev", phone="+919860000301", full_name="V2 Alice"
    )
    bob = await register_and_login(
        client, email="v2_bob@nexora.dev", phone="+919860000302", full_name="V2 Bob"
    )
    await register_and_login(
        client, email="v2_carol@nexora.dev", phone="+919860000303", full_name="V2 Carol"
    )

    # Funding intent inspect routes (/funding/{id} & /funding-intents/{id})
    f = await client.post(
        "/api/v1/funding",
        headers={"Authorization": f"Bearer {alice['access_token']}", "Idempotency-Key": str(uuid.uuid4())},
        json={"amount_minor": 30000, "currency": "INR", "sim_mode": "SUCCESS"},
    )
    assert f.status_code == 201
    fid = f.json()["transaction_id"]
    fi1 = await client.get(f"/api/v1/funding-intents/{fid}", headers={"Authorization": f"Bearer {alice['access_token']}"})
    fi2 = await client.get(f"/api/v1/funding/{fid}", headers={"Authorization": f"Bearer {alice['access_token']}"})
    assert fi1.status_code == 200 and fi2.status_code == 200
    assert fi1.json()["transaction_id"] == fid and fi1.json()["status"] == "SUCCEEDED"
    fi_other = await client.get(
        f"/api/v1/funding-intents/{fid}", headers={"Authorization": f"Bearer {bob['access_token']}"}
    )
    assert fi_other.status_code == 403

    # Pending withdrawal cancel releases held funds cleanly and refuses UNKNOWN cancellations
    wd_pending = await client.post(
        "/api/v1/withdrawals",
        headers={"Authorization": f"Bearer {alice['access_token']}", "Idempotency-Key": str(uuid.uuid4())},
        json={"amount_minor": 10000, "currency": "INR", "sim_mode": "DELAYED"},
    )
    assert wd_pending.status_code == 201, wd_pending.text
    wd_id = wd_pending.json()["transaction_id"]
    assert wd_pending.json()["status"] == "PENDING"

    w_mid = (
        await client.get("/api/v1/wallets", headers={"Authorization": f"Bearer {alice['access_token']}"})
    ).json()["items"][0]
    assert w_mid["available_balance_minor"] == 20000 and w_mid["held_balance_minor"] == 10000

    wd_cancel = await client.post(
        f"/api/v1/withdrawals/{wd_id}/cancel",
        headers={"Authorization": f"Bearer {alice['access_token']}", "Idempotency-Key": str(uuid.uuid4())},
    )
    assert wd_cancel.status_code == 200, wd_cancel.text
    assert wd_cancel.json()["status"] == "CANCELLED"
    assert wd_cancel.json()["hold_status"] == "RELEASED"

    w_after = (
        await client.get("/api/v1/wallets", headers={"Authorization": f"Bearer {alice['access_token']}"})
    ).json()["items"][0]
    assert w_after["available_balance_minor"] == 30000 and w_after["held_balance_minor"] == 0

    # UNKNOWN withdrawal must refuse cancellation
    wd_unk = await client.post(
        "/api/v1/withdrawals",
        headers={"Authorization": f"Bearer {alice['access_token']}", "Idempotency-Key": str(uuid.uuid4())},
        json={"amount_minor": 5000, "currency": "INR", "sim_mode": "TIMEOUT"},
    )
    assert wd_unk.status_code == 201
    assert wd_unk.json()["status"] == "UNKNOWN"
    wd_unk_cancel = await client.post(
        f"/api/v1/withdrawals/{wd_unk.json()['transaction_id']}/cancel",
        headers={"Authorization": f"Bearer {alice['access_token']}"},
    )
    assert wd_unk_cancel.status_code == 409

    # Strict reconciliation treats customer-cancelled withdrawals and TIMEOUT pending withdrawals cleanly (0 discrepancies)
    factory = get_session_factory()
    async with factory() as rec_db:
        recon_out = await run_reconciliation(rec_db, triggered_by_user_id=None, window_hours=24)
        await rec_db.commit()
    assert recon_out["open_discrepancies"] == 0
    assert recon_out["status_mismatch_count"] == 0
    assert recon_out["ledger_integrity"]["is_healthy"] is True

    # Bill split alias (/payment-requests/bill-splits)
    split = await client.post(
        "/api/v1/payment-requests/bill-splits",
        headers={"Authorization": f"Bearer {alice['access_token']}", "Idempotency-Key": str(uuid.uuid4())},
        json={
            "currency": "INR",
            "total_amount_minor": 100,
            "description": "Cab split",
            "participants": [{"identifier": "v2_bob@nexora.dev"}, {"identifier": "v2_carol@nexora.dev"}],
        },
    )
    assert split.status_code == 201, split.text
    assert [r["amount_minor"] for r in split.json()["requests"]] == [50, 50]

    # Transfer -> /payments/{id}/refunds alias -> Disputes with evidence + XSS scheme guard
    tr = await client.post(
        "/api/v1/transfers",
        headers={"Authorization": f"Bearer {alice['access_token']}", "Idempotency-Key": str(uuid.uuid4())},
        json={"recipient_email": "v2_bob@nexora.dev", "amount_minor": 8000, "currency": "INR"},
    )
    assert tr.status_code == 201
    tr_id = tr.json()["transaction_id"]

    p_refund = await client.post(
        f"/api/v1/payments/{tr_id}/refunds",
        headers={"Authorization": f"Bearer {bob['access_token']}", "Idempotency-Key": str(uuid.uuid4())},
        json={"amount_minor": 3000, "reason": "Partial adjustment"},
    )
    assert p_refund.status_code == 201, p_refund.text
    assert p_refund.json()["remaining_refundable_minor"] == 5000

    bad_ev = await client.post(
        "/api/v1/disputes",
        headers={"Authorization": f"Bearer {alice['access_token']}"},
        json={
            "transaction_id": tr_id,
            "reason_code": "DUPLICATE_CHARGE",
            "description": "Double charge investigation",
            "evidence": [{"title": "XSS", "attachment_url": "javascript:alert(1)"}],
        },
    )
    assert bad_ev.status_code == 422

    dsp = await client.post(
        "/api/v1/disputes",
        headers={"Authorization": f"Bearer {alice['access_token']}"},
        json={
            "transaction_id": tr_id,
            "reason_code": "DUPLICATE_CHARGE",
            "description": "Double charge investigation",
            "evidence": [{"title": "Invoice PDF", "attachment_url": "https://cdn.example.com/inv-1.pdf"}],
        },
    )
    assert dsp.status_code == 201, dsp.text
    dsp_id = dsp.json()["id"]
    assert len(dsp.json()["evidence_items"]) == 1

    ev2 = await client.post(
        f"/api/v1/disputes/{dsp_id}/evidence",
        headers={"Authorization": f"Bearer {alice['access_token']}"},
        json={"title": "Bank SMS Screenshot", "note": "Timestamped debit SMS"},
    )
    assert ev2.status_code == 201, ev2.text
    assert len(ev2.json()["evidence_items"]) == 2

    tx_det = await client.get(f"/api/v1/transactions/{tr_id}", headers={"Authorization": f"Bearer {alice['access_token']}"})
    assert tx_det.status_code == 200
    assert len(tx_det.json()["disputes"][0]["evidence_items"]) == 2


@pytest.mark.asyncio
async def test_outbox_kafka_envelope_and_age_gauge(client: AsyncClient):
    """Verify Kafka outbox envelope includes occurred_at/data and flush_outbox_batch updates oldest age gauge."""
    created_ts = datetime.now(UTC) - timedelta(seconds=12)
    claimed = ClaimedOutboxEvent(
        id=uuid.uuid4(),
        aggregate_type="TRANSFER",
        aggregate_id=str(uuid.uuid4()),
        event_type="TRANSFER_COMPLETED",
        event_version=1,
        topic="nexora.events.transfers",
        partition_key="wallet-1",
        payload={"request_id": "corr-12345", "amount_formatted": "₹100.00"},
        retry_count=0,
        created_at=created_ts,
    )
    env = build_outbox_kafka_envelope(claimed)
    assert env["occurred_at"] == created_ts.isoformat()
    assert env["correlation_id"] == "corr-12345"
    assert env["data"] == claimed.payload
    assert env["payload"] == claimed.payload

    stats = await flush_outbox_batch(limit=10)
    assert "published" in stats
    assert OUTBOX_OLDEST_PENDING_AGE_SECONDS._value.get() >= 0.0


def test_openapi_schema_has_all_srs_v2_routes():
    """Ensure regenerated OpenAPI schema includes all SRS v2.0 paths."""
    spec_path = Path(__file__).resolve().parents[2] / "docs" / "api" / "openapi.json"
    schema = json.loads(spec_path.read_text(encoding="utf-8"))
    paths = set(schema["paths"].keys())
    for required in (
        "/api/v1/funding/{transaction_id}",
        "/api/v1/funding-intents/{transaction_id}",
        "/api/v1/withdrawals/{withdrawal_id}/cancel",
        "/api/v1/payment-requests/bill-splits",
        "/api/v1/payments/{transaction_id}/refunds",
        "/api/v1/disputes/{dispute_id}/evidence",
    ):
        assert required in paths, f"Missing OpenAPI path {required}"
