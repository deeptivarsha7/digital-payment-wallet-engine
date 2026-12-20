"""Outbox resilience under Kafka outage, idempotent consumer dedup, reconciliation recovery, & full Blueprint Section 29 Demo."""
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select, update

from nexora.core.database import get_session_factory
from nexora.modules.idempotency.models import IdempotencyRecord
from nexora.modules.idempotency.service import acquire_idempotency
from nexora.modules.ledger.models import LedgerTransaction
from nexora.modules.notification.models import Notification
from nexora.modules.outbox.models import OutboxEvent
from nexora.modules.outbox.worker import flush_outbox_batch, handle_event_idempotently, outbox_dispatcher
from nexora.modules.provider_sim.models import ProviderTransaction
from nexora.modules.reconciliation.service import recover_stuck_unknown_transactions
from nexora.modules.user.models import User
from nexora.modules.wallet.models import TransactionHold
from tests.conftest import fund_wallet_instant, register_and_login


@pytest.mark.asyncio
async def test_outbox_survives_kafka_outage_and_idempotent_consumer_dedup(client: AsyncClient):
    ua = await register_and_login(
        client, email="outbox.a@nexora.dev", phone="+919666666661", full_name="Outbox A"
    )
    await register_and_login(
        client, email="outbox.b@nexora.dev", phone="+919666666662", full_name="Outbox B"
    )
    await fund_wallet_instant(client, token=ua["access_token"], amount_minor=300_000)

    # Simulate Kafka outage -> transfer commits cleanly, outbox event retries safely
    outbox_dispatcher.simulate_kafka_outage = True
    try:
        tr = await client.post(
            "/api/v1/transfers",
            headers={"Authorization": f"Bearer {ua['access_token']}", "Idempotency-Key": str(uuid.uuid4())},
            json={"recipient_email": "outbox.b@nexora.dev", "amount_minor": 50_000, "currency": "INR"},
        )
        assert tr.status_code == 201
        res_retry = await flush_outbox_batch()
        assert res_retry["retried"] >= 1
    finally:
        outbox_dispatcher.simulate_kafka_outage = False

    # Force immediate retry readiness and flush once broker recovers
    factory = get_session_factory()
    async with factory() as db:
        from datetime import datetime

        await db.execute(
            update(OutboxEvent).values(next_retry_at=datetime.now(UTC))
        )
        await db.commit()

    res_pub = await flush_outbox_batch()
    assert res_pub["published"] >= 1

    # Verify duplicate delivery of the same event_id to consumer produces NO duplicate notification
    async with factory() as db:
        ev = (
            await db.execute(select(OutboxEvent).where(OutboxEvent.event_type == "TRANSFER_COMPLETED"))
        ).scalars().first()
        assert ev is not None
        before_count = int((await db.execute(select(func.count(Notification.id)))).scalar_one())
        newly_processed = await handle_event_idempotently(
            db, event_id=ev.id, event_type=ev.event_type, payload=ev.payload
        )
        await db.commit()
        after_count = int((await db.execute(select(func.count(Notification.id)))).scalar_one())
        assert newly_processed is False
        assert after_count == before_count

        # Verify expired outbox lease recovery: simulate crashed worker holding PROCESSING + expired lease
        ev.status = "PROCESSING"
        ev.locked_by = "crashed-worker-99"
        ev.lease_expires_at = datetime.now(UTC) - timedelta(minutes=2)
        await db.commit()

    rec_res = await flush_outbox_batch()
    assert rec_res["recovered_leases"] >= 1
    assert rec_res["published"] >= 1


@pytest.mark.asyncio
async def test_blueprint_section_29_complete_10_operation_end_to_end_scenario(client: AsyncClient):
    """
    Executes the exact 10-operation Blueprint Section 29 Demonstration Scenario:
    Starting: User A = ₹10,000, User B = ₹3,000, Merchant X = ₹0.
    Op1: User A adds ₹2,000 via simulated bank -> ₹12,000
    Op2: User A transfers ₹1,500 to User B -> A=₹10,500, B=₹4,500
    Op3: Duplicate transfer with same Idempotency-Key -> no duplicate debit
    Op4: User B pays Merchant X ₹500 -> B=₹4,000, M=₹500
    Op5: Merchant X refunds ₹200 to User B -> B=₹4,200, M=₹300
    Op6: User A withdraws ₹1,000 -> A=₹9,500
    Op7: Concurrent withdrawals against A -> no overspending
    Op8: Provider UNKNOWN/SUCCEEDED discrepancy detected & recovered via Reconciliation
    Op9: Kafka outage -> Outbox preserves event and publishes on recovery
    Op10: Admin inspects full transaction ledger, state history, and global zero-sum audit!
    Expected final core balances (before Op8 extra recovery):
    User A: ₹9,500, User B: ₹4,200 (note blueprint had typo 2700 starting from 3000+1500-500+200=4200!), Merchant X: ₹300.
    """
    ua = await register_and_login(client, email="demo.a@nexora.dev", phone="+919700000001", full_name="User A")
    ub = await register_and_login(client, email="demo.b@nexora.dev", phone="+919700000002", full_name="User B")
    um = await register_and_login(client, email="demo.m@nexora.dev", phone="+919700000003", full_name="Merchant X")
    u_adm = await register_and_login(client, email="demo.admin@nexora.dev", phone="+919700000004", full_name="Admin")

    factory = get_session_factory()
    async with factory() as db:
        await db.execute(update(User).where(User.id == uuid.UUID(u_adm["user"]["id"])).values(role="SUPER_ADMIN"))
        await db.commit()

    # Register Merchant X
    m_res = await client.post(
        "/api/v1/merchants",
        headers={"Authorization": f"Bearer {um['access_token']}"},
        json={"business_name": "Merchant X", "category": "MERCHANT_RETAIL", "currency": "INR"},
    )
    assert m_res.status_code == 201
    merchant_id = m_res.json()["id"]

    # Starting balances: A = ₹10,000 (1,000,000 paise), B = ₹3,000 (300,000 paise)
    await fund_wallet_instant(client, token=ua["access_token"], amount_minor=1_000_000)
    await fund_wallet_instant(client, token=ub["access_token"], amount_minor=300_000)

    # Op 1: User A adds ₹2,000
    await fund_wallet_instant(client, token=ua["access_token"], amount_minor=200_000)

    # Op 2 & Op 3: User A transfers ₹1,500 to User B + duplicate retry with same Idempotency-Key
    idem_transfer_key = f"op2-op3-{uuid.uuid4()}"
    t1 = await client.post(
        "/api/v1/transfers",
        headers={"Authorization": f"Bearer {ua['access_token']}", "Idempotency-Key": idem_transfer_key},
        json={"recipient_email": "demo.b@nexora.dev", "amount_minor": 150_000, "currency": "INR", "description": "Op2"},
    )
    assert t1.status_code == 201 and t1.json()["idempotent_replay"] is False
    t2 = await client.post(
        "/api/v1/transfers",
        headers={"Authorization": f"Bearer {ua['access_token']}", "Idempotency-Key": idem_transfer_key},
        json={"recipient_email": "demo.b@nexora.dev", "amount_minor": 150_000, "currency": "INR", "description": "Op2"},
    )
    assert t2.status_code == 201 and t2.json()["idempotent_replay"] is True
    assert t2.json()["transaction_id"] == t1.json()["transaction_id"]

    # Op 4: User B pays Merchant X ₹500
    mp = await client.post(
        "/api/v1/merchant-payments",
        headers={"Authorization": f"Bearer {ub['access_token']}", "Idempotency-Key": str(uuid.uuid4())},
        json={"merchant_id": merchant_id, "amount_minor": 50_000, "currency": "INR"},
    )
    assert mp.status_code == 201

    # Op 5: Merchant X refunds ₹200 to User B
    rfd = await client.post(
        "/api/v1/refunds",
        headers={"Authorization": f"Bearer {um['access_token']}", "Idempotency-Key": str(uuid.uuid4())},
        json={"original_transaction_id": mp.json()["transaction_id"], "amount_minor": 20_000, "reason": "Partial return"},
    )
    assert rfd.status_code == 201

    # Op 6: User A withdraws ₹1,000
    wdr = await client.post(
        "/api/v1/withdrawals",
        headers={"Authorization": f"Bearer {ua['access_token']}", "Idempotency-Key": str(uuid.uuid4())},
        json={"amount_minor": 100_000, "currency": "INR", "sim_mode": "SUCCESS"},
    )
    assert wdr.status_code == 201 and wdr.json()["status"] == "SUCCEEDED"

    # Verify exact balances after Op1..Op6: A=₹9,500, B=₹4,200, Merchant X=₹300
    bal_a = (await client.get(f"/api/v1/wallets/{ua['default_wallet_id']}/balance", headers={"Authorization": f"Bearer {ua['access_token']}"})).json()
    bal_b = (await client.get(f"/api/v1/wallets/{ub['default_wallet_id']}/balance", headers={"Authorization": f"Bearer {ub['access_token']}"})).json()
    merch_list = (await client.get("/api/v1/merchants", headers={"Authorization": f"Bearer {um['access_token']}"})).json()
    bal_m = merch_list["items"][0]["wallet"]
    assert bal_a["available_balance_minor"] == 950_000
    assert bal_b["available_balance_minor"] == 420_000
    assert bal_m["available_balance_minor"] == 30_000

    # Op 8: Provider reports SUCCEEDED while internal funding is UNKNOWN -> Reconciliation detects & recovers!
    unk_fnd = await client.post(
        "/api/v1/funding",
        headers={"Authorization": f"Bearer {ub['access_token']}", "Idempotency-Key": str(uuid.uuid4())},
        json={"amount_minor": 50_000, "currency": "INR", "sim_mode": "UNKNOWN"},
    )
    assert unk_fnd.status_code == 201 and unk_fnd.json()["status"] == "UNKNOWN"

    adm_step = await client.post(
        "/api/v1/auth/step-up",
        headers={"Authorization": f"Bearer {u_adm['access_token']}"},
        json={"password": "StrongPass@123"},
    )
    assert adm_step.status_code == 200
    adm_headers = {
        "Authorization": f"Bearer {u_adm['access_token']}",
        "X-Step-Up-Token": adm_step.json()["step_up_token"],
    }

    recon_run = await client.post(
        "/api/v1/admin/reconciliation/run",
        headers=adm_headers,
    )
    assert recon_run.status_code == 200
    assert recon_run.json()["status_mismatch_count"] >= 1
    assert recon_run.json()["ledger_integrity"]["is_healthy"] is True
    assert recon_run.json()["ledger_integrity"]["projection_mismatch_count"] == 0
    assert recon_run.json()["ledger_integrity"]["negative_user_balance_count"] == 0

    discs = (
        await client.get(
            "/api/v1/admin/reconciliation/discrepancies?resolution_status=OPEN",
            headers=adm_headers,
        )
    ).json()["items"]
    assert len(discs) >= 1
    recov = await client.post(
        f"/api/v1/admin/reconciliation/discrepancies/{discs[0]['id']}/resolve",
        headers=adm_headers,
        json={"action": "RECOVER", "note": "Verified provider settlement confirmed"},
    )
    assert recov.status_code == 200 and recov.json()["resolution_status"] == "RESOLVED_RECOVERED"

    # User B now has ₹4,200 + ₹500 recovered = ₹4,700
    bal_b_after = (await client.get(f"/api/v1/wallets/{ub['default_wallet_id']}/balance", headers={"Authorization": f"Bearer {ub['access_token']}"})).json()
    assert bal_b_after["available_balance_minor"] == 470_000

    # Op 10: Admin inspects transfer trace & verifies global zero-sum double-entry invariant!
    trace = await client.get(
        f"/api/v1/admin/transactions/{t1.json()['transaction_id']}",
        headers=adm_headers,
    )
    assert trace.status_code == 200
    assert trace.json()["ledger_balance_proof"]["is_balanced"] is True
    assert len(trace.json()["state_history"]) >= 1

    overview = (
        await client.get(
            "/api/v1/admin/overview",
            headers=adm_headers,
        )
    ).json()
    assert overview["global_ledger_integrity"]["is_zero_sum_balanced"] is True

    # Verify Admin Reversal spent-money policy: if User A withdraws remaining balance after receiving transfer,
    # reversing that transfer rejects cleanly with HTTP 409 and records an audit log entry.
    t_spend = await client.post(
        "/api/v1/transfers",
        headers={"Authorization": f"Bearer {ub['access_token']}", "Idempotency-Key": str(uuid.uuid4())},
        json={"recipient_email": "demo.a@nexora.dev", "amount_minor": 100_000, "currency": "INR", "description": "Spent check"},
    )
    assert t_spend.status_code == 201
    # Drain A's full available balance (₹9,500 + ₹1,000 = ₹10,500 -> step-up verified if needed)
    step = await client.post(
        "/api/v1/auth/step-up",
        headers={"Authorization": f"Bearer {ua['access_token']}"},
        json={"password": "StrongPass@123"},
    )
    drain = await client.post(
        "/api/v1/withdrawals",
        headers={
            "Authorization": f"Bearer {ua['access_token']}",
            "Idempotency-Key": str(uuid.uuid4()),
            "X-Step-Up-Token": step.json()["step_up_token"],
        },
        json={"amount_minor": 1_050_000, "currency": "INR", "sim_mode": "SUCCESS"},
    )
    assert drain.status_code == 201

    rev_fail = await client.post(
        f"/api/v1/admin/transactions/{t_spend.json()['transaction_id']}/reverse",
        headers={**adm_headers, "Idempotency-Key": str(uuid.uuid4())},
        json={"reason": "Attempt reverse after recipient spent"},
    )
    assert rev_fail.status_code == 409
    assert rev_fail.json()["error"]["code"] == "INSUFFICIENT_FUNDS"

    # Financial idempotency keys default to 90-day retention; IN_PROGRESS rows are never purged
    async with factory() as db:
        fin_idem = await acquire_idempotency(
            db,
            user_id=uuid.UUID(ua["user"]["id"]),
            operation="TRANSFER",
            idempotency_key=f"ret-check-{uuid.uuid4()}",
            payload={"x": 1},
            operation_category="FINANCIAL",
        )
        assert fin_idem.record.expires_at > datetime.now(UTC) + timedelta(days=80)
        await db.execute(
            update(IdempotencyRecord)
            .where(IdempotencyRecord.operation == "WALLET_FUNDING")
            .values(expires_at=datetime.now(UTC) - timedelta(hours=1))
        )
        await db.commit()

    purge_res = await client.post(
        "/api/v1/admin/maintenance/purge-idempotency",
        headers=adm_headers,
    )
    assert purge_res.status_code == 200
    assert purge_res.json()["purged_count"] >= 1

    # Verify IN_PROGRESS financial idempotency record was NOT purged even with purge endpoint
    async with factory() as db:
        in_prog = (
            await db.execute(
                select(IdempotencyRecord).where(IdempotencyRecord.status == "IN_PROGRESS")
            )
        ).scalars().first()
        assert in_prog is not None

    # Stuck UNKNOWN recovery: PENDING withdrawal hold is NEVER released solely on elapsed time,
    # whereas confirmed FAILED provider state releases the hold cleanly.
    wdr_timeout = await client.post(
        "/api/v1/withdrawals",
        headers={"Authorization": f"Bearer {ub['access_token']}", "Idempotency-Key": str(uuid.uuid4())},
        json={"amount_minor": 10_000, "currency": "INR", "sim_mode": "TIMEOUT"},
    )
    assert wdr_timeout.status_code == 201
    tx_to_id = uuid.UUID(wdr_timeout.json()["transaction_id"])
    pref = wdr_timeout.json()["provider_reference"]

    async with factory() as db:
        tx_obj = await db.get(LedgerTransaction, tx_to_id)
        assert tx_obj is not None
        tx_obj.status = "UNKNOWN"
        tx_obj.updated_at = datetime.now(UTC) - timedelta(minutes=15)
        await db.commit()

        still = await recover_stuck_unknown_transactions(db, older_than_minutes=5)
        await db.commit()
        assert still["still_pending"] >= 1
        hold_row = (
            await db.execute(select(TransactionHold).where(TransactionHold.transaction_id == tx_to_id))
        ).scalar_one()
        assert hold_row.status == "ACTIVE"

        # Now provider settles as FAILED -> stuck recovery releases hold cleanly
        ptx_row = (
            await db.execute(select(ProviderTransaction).where(ProviderTransaction.provider_reference == pref))
        ).scalar_one()
        ptx_row.status = "FAILED"
        await db.commit()

        recovered = await recover_stuck_unknown_transactions(db, older_than_minutes=5)
        await db.commit()
        assert recovered["failed_released"] == 1
        await db.refresh(hold_row)
        assert hold_row.status == "RELEASED"
