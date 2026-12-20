"""Concurrency & Idempotency tests: 100 concurrent withdrawals, 2-way deadlock test, duplicate races."""
import asyncio
import uuid

import pytest
from httpx import AsyncClient

from tests.conftest import fund_wallet_instant, register_and_login


@pytest.mark.asyncio
async def test_100_concurrent_withdrawals_prevent_overspending(client: AsyncClient):
    """
    Mandatory blueprint concurrency test:
    Initial balance = ₹1,000 (100,000 paise).
    Fire 100 concurrent withdrawals of ₹100 (10,000 paise).
    Expected: Exactly 10 succeed, 90 fail (409 INSUFFICIENT_FUNDS), final balance == 0, ledger consistent.
    """
    u = await register_and_login(
        client, email="conc.wdr@nexora.dev", phone="+919333333331", full_name="Concurrency User"
    )
    token = u["access_token"]
    wallet_id = u["default_wallet_id"]
    await fund_wallet_instant(client, token=token, amount_minor=100_000)

    async def _withdraw_one(idx: int) -> int:
        resp = await client.post(
            "/api/v1/withdrawals",
            headers={
                "Authorization": f"Bearer {token}",
                "Idempotency-Key": f"conc-wdr-{idx}",
            },
            json={"amount_minor": 10_000, "currency": "INR", "sim_mode": "SUCCESS"},
        )
        return resp.status_code

    statuses = await asyncio.gather(*[_withdraw_one(i) for i in range(100)])
    assert statuses.count(201) == 10
    assert statuses.count(409) == 90

    bal = await client.get(
        f"/api/v1/wallets/{wallet_id}/balance",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert bal.status_code == 200
    assert bal.json()["available_balance_minor"] == 0
    assert bal.json()["held_balance_minor"] == 0
    assert bal.json()["total_balance_minor"] == 0

    verify = await client.get(
        f"/api/v1/wallets/{wallet_id}/verify-ledger",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert verify.json()["all_accounts_consistent"] is True


@pytest.mark.asyncio
async def test_two_way_simultaneous_transfers_deadlock_free(client: AsyncClient):
    """A->B and B->A executing simultaneously must never deadlock due to deterministic sorted account locks."""
    ua = await register_and_login(
        client, email="twoway.a@nexora.dev", phone="+919333333332", full_name="User A"
    )
    ub = await register_and_login(
        client, email="twoway.b@nexora.dev", phone="+919333333333", full_name="User B"
    )
    await fund_wallet_instant(client, token=ua["access_token"], amount_minor=500_000)
    await fund_wallet_instant(client, token=ub["access_token"], amount_minor=500_000)

    async def _a_to_b(i: int) -> int:
        r = await client.post(
            "/api/v1/transfers",
            headers={"Authorization": f"Bearer {ua['access_token']}", "Idempotency-Key": f"ab-{i}"},
            json={"recipient_email": "twoway.b@nexora.dev", "amount_minor": 10_000, "currency": "INR"},
        )
        return r.status_code

    async def _b_to_a(i: int) -> int:
        r = await client.post(
            "/api/v1/transfers",
            headers={"Authorization": f"Bearer {ub['access_token']}", "Idempotency-Key": f"ba-{i}"},
            json={"recipient_email": "twoway.a@nexora.dev", "amount_minor": 5_000, "currency": "INR"},
        )
        return r.status_code

    results = await asyncio.gather(*([_a_to_b(i) for i in range(10)] + [_b_to_a(i) for i in range(10)]))
    assert all(code == 201 for code in results)

    bal_a = (
        await client.get(
            f"/api/v1/wallets/{ua['default_wallet_id']}/balance",
            headers={"Authorization": f"Bearer {ua['access_token']}"},
        )
    ).json()
    bal_b = (
        await client.get(
            f"/api/v1/wallets/{ub['default_wallet_id']}/balance",
            headers={"Authorization": f"Bearer {ub['access_token']}"},
        )
    ).json()
    assert bal_a["available_balance_minor"] == 500_000 - 100_000 + 50_000
    assert bal_b["available_balance_minor"] == 500_000 + 100_000 - 50_000


@pytest.mark.asyncio
async def test_idempotency_replay_mismatch_and_concurrent_duplicate(client: AsyncClient):
    ua = await register_and_login(
        client, email="idem.a@nexora.dev", phone="+919333333334", full_name="Idem A"
    )
    await register_and_login(
        client, email="idem.b@nexora.dev", phone="+919333333335", full_name="Idem B"
    )
    await fund_wallet_instant(client, token=ua["access_token"], amount_minor=200_000)

    key = f"dup-key-{uuid.uuid4()}"
    payload = {"recipient_email": "idem.b@nexora.dev", "amount_minor": 50_000, "currency": "INR"}

    # Fire 10 concurrent identical transfer requests with the same Idempotency-Key
    async def _send():
        return await client.post(
            "/api/v1/transfers",
            headers={"Authorization": f"Bearer {ua['access_token']}", "Idempotency-Key": key},
            json=payload,
        )

    resps = await asyncio.gather(*[_send() for _ in range(10)])
    assert all(r.status_code == 201 for r in resps)
    tx_ids = {r.json()["transaction_id"] for r in resps}
    assert len(tx_ids) == 1  # Executed strictly once!

    # Balance debited only once
    bal = (
        await client.get(
            f"/api/v1/wallets/{ua['default_wallet_id']}/balance",
            headers={"Authorization": f"Bearer {ua['access_token']}"},
        )
    ).json()
    assert bal["available_balance_minor"] == 150_000

    # Same key with different payload -> rejected
    mismatch = await client.post(
        "/api/v1/transfers",
        headers={"Authorization": f"Bearer {ua['access_token']}", "Idempotency-Key": key},
        json={"recipient_email": "idem.b@nexora.dev", "amount_minor": 60_000, "currency": "INR"},
    )
    assert mismatch.status_code == 422
    assert mismatch.json()["error"]["code"] == "IDEMPOTENCY_PAYLOAD_MISMATCH"
