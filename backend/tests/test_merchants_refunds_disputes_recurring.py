"""Tests for merchants, QR links, settlements, partial refunds, disputes, recurring payments, and statements."""
import uuid

import pytest
from httpx import AsyncClient

from tests.conftest import fund_wallet_instant, register_and_login


@pytest.mark.asyncio
async def test_merchant_qr_partial_refunds_settlement_and_statements(client: AsyncClient):
    cust = await register_and_login(
        client, email="cust.m@nexora.dev", phone="+919555555551", full_name="Customer M"
    )
    merch_u = await register_and_login(
        client, email="merch.owner@nexora.dev", phone="+919555555552", full_name="Merchant Owner"
    )
    await fund_wallet_instant(client, token=cust["access_token"], amount_minor=500_000)  # ₹5,000

    m_reg = await client.post(
        "/api/v1/merchants",
        headers={"Authorization": f"Bearer {merch_u['access_token']}"},
        json={"business_name": "Nexora Coffee Roasters", "category": "FOOD_DINING", "currency": "INR"},
    )
    assert m_reg.status_code == 201
    merchant_id = m_reg.json()["id"]

    link = await client.post(
        f"/api/v1/merchants/{merchant_id}/payment-links",
        headers={"Authorization": f"Bearer {merch_u['access_token']}"},
        json={"amount_minor": 100_000, "currency": "INR", "description": "Espresso Pack"},
    )
    assert link.status_code == 201
    link_ref = link.json()["reference"]

    # Pay via QR payment link
    pay = await client.post(
        "/api/v1/merchant-payments",
        headers={"Authorization": f"Bearer {cust['access_token']}", "Idempotency-Key": str(uuid.uuid4())},
        json={"payment_link_reference": link_ref},
    )
    assert pay.status_code == 201
    tx_id = pay.json()["transaction_id"]

    # Multiple partial refunds: ₹300 then ₹400, then ₹500 (exceeds remaining ₹300 -> 422!)
    r1 = await client.post(
        "/api/v1/refunds",
        headers={"Authorization": f"Bearer {merch_u['access_token']}", "Idempotency-Key": str(uuid.uuid4())},
        json={"original_transaction_id": tx_id, "amount_minor": 30_000, "reason": "Item 1 returned"},
    )
    assert r1.status_code == 201
    assert r1.json()["original_transaction_status"] == "PARTIALLY_REFUNDED"
    assert r1.json()["remaining_refundable_minor"] == 70_000

    r2 = await client.post(
        "/api/v1/refunds",
        headers={"Authorization": f"Bearer {merch_u['access_token']}", "Idempotency-Key": str(uuid.uuid4())},
        json={"original_transaction_id": tx_id, "amount_minor": 70_000, "reason": "Remaining returned"},
    )
    assert r2.status_code == 201
    assert r2.json()["original_transaction_status"] == "REFUNDED"

    r_over = await client.post(
        "/api/v1/refunds",
        headers={"Authorization": f"Bearer {merch_u['access_token']}", "Idempotency-Key": str(uuid.uuid4())},
        json={"original_transaction_id": tx_id, "amount_minor": 1_000, "reason": "Over-refund attempt"},
    )
    assert r_over.status_code == 409

    # New payment ₹2,000 + Merchant Settlement ₹1,500
    pay2 = await client.post(
        "/api/v1/merchant-payments",
        headers={"Authorization": f"Bearer {cust['access_token']}", "Idempotency-Key": str(uuid.uuid4())},
        json={"merchant_id": merchant_id, "amount_minor": 200_000, "currency": "INR"},
    )
    assert pay2.status_code == 201

    stl = await client.post(
        f"/api/v1/merchants/{merchant_id}/settlements",
        headers={"Authorization": f"Bearer {merch_u['access_token']}", "Idempotency-Key": str(uuid.uuid4())},
        json={"amount_minor": 150_000},
    )
    assert stl.status_code == 201

    # PDF Receipt & CSV/PDF Statements + Spending Analytics
    pdf_receipt = await client.get(
        f"/api/v1/transactions/{pay2.json()['transaction_id']}/receipt?format=pdf",
        headers={"Authorization": f"Bearer {cust['access_token']}"},
    )
    assert (
        pdf_receipt.status_code == 200
        and pdf_receipt.content.startswith(b"%PDF-1.4")
        and b"NEXAPAY -- OFFICIAL TRANSACTION RECEIPT" in pdf_receipt.content
        and b"%%EOF" in pdf_receipt.content
    )

    pdf_stmt = await client.get(
        "/api/v1/statements?format=pdf",
        headers={"Authorization": f"Bearer {cust['access_token']}"},
    )
    assert (
        pdf_stmt.status_code == 200
        and pdf_stmt.content.startswith(b"%PDF-1.4")
        and b"NEXAPAY STATEMENT" in pdf_stmt.content
        and b"%%EOF" in pdf_stmt.content
    )

    csv_stmt = await client.get(
        "/api/v1/statements?format=csv",
        headers={"Authorization": f"Bearer {cust['access_token']}"},
    )
    assert csv_stmt.status_code == 200 and "reference" in csv_stmt.text

    analytics = await client.get(
        "/api/v1/analytics/spending?currency=INR",
        headers={"Authorization": f"Bearer {cust['access_token']}"},
    )
    assert analytics.status_code == 200 and analytics.json()["total_spent_minor"] > 0


@pytest.mark.asyncio
async def test_payment_requests_disputes_and_recurring_payments(client: AsyncClient):
    ua = await register_and_login(
        client, email="flow.a@nexora.dev", phone="+919555555553", full_name="Flow A"
    )
    ub = await register_and_login(
        client, email="flow.b@nexora.dev", phone="+919555555554", full_name="Flow B"
    )
    await fund_wallet_instant(client, token=ua["access_token"], amount_minor=500_000)

    # B requests ₹500 from A -> A accepts
    pr = await client.post(
        "/api/v1/payment-requests",
        headers={"Authorization": f"Bearer {ub['access_token']}", "Idempotency-Key": str(uuid.uuid4())},
        json={"payer_email": "flow.a@nexora.dev", "amount_minor": 50_000, "currency": "INR", "description": "Lunch"},
    )
    assert pr.status_code == 201
    pr_id = pr.json()["id"]

    acc = await client.post(
        f"/api/v1/payment-requests/{pr_id}/accept",
        headers={"Authorization": f"Bearer {ua['access_token']}", "Idempotency-Key": str(uuid.uuid4())},
    )
    assert acc.status_code == 200 and acc.json()["status"] == "ACCEPTED"
    tx_id = acc.json()["transfer"]["transaction_id"]

    # A raises a dispute on the transaction
    dsp = await client.post(
        "/api/v1/disputes",
        headers={"Authorization": f"Bearer {ua['access_token']}"},
        json={"transaction_id": tx_id, "reason_code": "DUPLICATE_CHARGE", "description": "Charged twice for lunch"},
    )
    assert dsp.status_code == 201 and dsp.json()["status"] == "OPEN"

    # A schedules an immediate recurring transfer of ₹100 to B
    rec = await client.post(
        "/api/v1/recurring-payments",
        headers={"Authorization": f"Bearer {ua['access_token']}"},
        json={
            "recipient_email": "flow.b@nexora.dev",
            "amount_minor": 10_000,
            "currency": "INR",
            "frequency": "MONTHLY",
            "max_executions": 3,
            "start_immediately": True,
        },
    )
    assert rec.status_code == 201 and rec.json()["execution_count"] == 1
