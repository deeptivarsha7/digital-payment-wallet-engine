"""Integration, concurrency, and accounting tests for multi-currency FX exchange, saved beneficiaries, cashflow analytics, and QR link lookup."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from nexora.core.database import get_session_factory
from nexora.core.enums import PostingPhase
from nexora.modules.account.models import LedgerAccount
from nexora.modules.fx.models import FxConversion, FxQuote
from nexora.modules.fx.rates import calculate_fx_conversion
from nexora.modules.ledger.models import LedgerPostingBatch
from nexora.modules.ledger.service import verify_account_ledger_integrity
from nexora.modules.reconciliation.service import run_reconciliation
from tests.conftest import fund_wallet_instant, register_and_login


@pytest.mark.asyncio
async def test_fx_conversion_dual_currency_conservation_and_fee_accounting(client: AsyncClient):
    """FX conversion locks quote, enforces single-currency conservation per leg, books FX_SELL/FX_BUY batches, and reconciles cleanly."""
    reg = await register_and_login(
        client,
        email="fx.trader@nexora.dev",
        phone="+919860000101",
        full_name="FX Trader",
        currency="INR",
    )
    tok = reg["access_token"]
    inr_wallet_id = reg["default_wallet_id"]

    await fund_wallet_instant(client, token=tok, amount_minor=2_000_000, currency="INR", wallet_id=inr_wallet_id)

    usd_resp = await client.post(
        "/api/v1/wallets",
        headers={"Authorization": f"Bearer {tok}"},
        json={"currency": "USD", "label": "USD Vault"},
    )
    assert usd_resp.status_code == 201
    usd_wallet_id = usd_resp.json()["id"]

    jpy_resp = await client.post(
        "/api/v1/wallets",
        headers={"Authorization": f"Bearer {tok}"},
        json={"currency": "JPY", "label": "Tokyo Travel"},
    )
    assert jpy_resp.status_code == 201
    jpy_wallet_id = jpy_resp.json()["id"]

    # 1. Request locked INR -> USD quote for ₹10,000 (1,000,000 paise)
    quote_resp = await client.post(
        "/api/v1/fx/quote",
        headers={"Authorization": f"Bearer {tok}"},
        json={"source_currency": "INR", "target_currency": "USD", "gross_source_minor": 1_000_000},
    )
    assert quote_resp.status_code == 201, quote_resp.text
    quote = quote_resp.json()
    expected = calculate_fx_conversion(
        source_currency="INR", target_currency="USD", gross_source_minor=1_000_000
    )
    assert quote["fee_minor"] == expected.fee_minor
    assert quote["net_source_minor"] == expected.net_source_minor
    assert quote["target_amount_minor"] == expected.target_amount_minor
    assert Decimal(quote["exchange_rate"]) == expected.exchange_rate

    # 2. Execute atomic FX swap + verify idempotent replay + reject payload mutation
    idem_key = f"fx-idem-{uuid.uuid4()}"
    conv_resp = await client.post(
        "/api/v1/fx/convert",
        headers={"Authorization": f"Bearer {tok}", "Idempotency-Key": idem_key},
        json={
            "source_wallet_id": inr_wallet_id,
            "destination_wallet_id": usd_wallet_id,
            "gross_source_minor": 1_000_000,
            "quote_id": quote["id"],
        },
    )
    assert conv_resp.status_code == 201, conv_resp.text
    conv_data = conv_resp.json()
    assert conv_data["idempotent_replay"] is False
    assert conv_data["target_amount_minor"] == expected.target_amount_minor

    replay_resp = await client.post(
        "/api/v1/fx/convert",
        headers={"Authorization": f"Bearer {tok}", "Idempotency-Key": idem_key},
        json={
            "source_wallet_id": inr_wallet_id,
            "destination_wallet_id": usd_wallet_id,
            "gross_source_minor": 1_000_000,
            "quote_id": quote["id"],
        },
    )
    assert replay_resp.status_code == 201
    assert replay_resp.json()["idempotent_replay"] is True
    assert replay_resp.json()["conversion_id"] == conv_data["conversion_id"]

    mismatch_resp = await client.post(
        "/api/v1/fx/convert",
        headers={"Authorization": f"Bearer {tok}", "Idempotency-Key": idem_key},
        json={
            "source_wallet_id": inr_wallet_id,
            "destination_wallet_id": usd_wallet_id,
            "gross_source_minor": 500_000,
            "quote_id": quote["id"],
        },
    )
    assert mismatch_resp.status_code == 422

    # 3. Execute INR -> JPY (0-decimal currency precision) directly without quote_id
    jpy_swap = await client.post(
        "/api/v1/fx/convert",
        headers={"Authorization": f"Bearer {tok}", "Idempotency-Key": str(uuid.uuid4())},
        json={
            "source_wallet_id": inr_wallet_id,
            "destination_wallet_id": jpy_wallet_id,
            "gross_source_minor": 500_000,
        },
    )
    assert jpy_swap.status_code == 201, jpy_swap.text
    jpy_expected = calculate_fx_conversion(
        source_currency="INR", target_currency="JPY", gross_source_minor=500_000
    )
    assert jpy_swap.json()["target_amount_minor"] == jpy_expected.target_amount_minor

    # 4. Verify posting batches, quote status, balance projections & global reconciliation
    factory = get_session_factory()
    async with factory() as db:
        sell_id = uuid.UUID(conv_data["sell_transaction_id"])
        buy_id = uuid.UUID(conv_data["buy_transaction_id"])
        sell_batch = (
            await db.execute(select(LedgerPostingBatch).where(LedgerPostingBatch.transaction_id == sell_id))
        ).scalar_one()
        buy_batch = (
            await db.execute(select(LedgerPostingBatch).where(LedgerPostingBatch.transaction_id == buy_id))
        ).scalar_one()
        assert sell_batch.posting_phase == PostingPhase.FX_SELL.value
        assert buy_batch.posting_phase == PostingPhase.FX_BUY.value
        assert sell_batch.fee_minor == expected.fee_minor

        q_row = await db.get(FxQuote, uuid.UUID(quote["id"]))
        assert q_row is not None and q_row.status == "EXECUTED"

        conv_row = await db.get(FxConversion, uuid.UUID(conv_data["conversion_id"]))
        assert conv_row is not None and conv_row.buy_transaction_id == buy_id

        acct_ids = list((await db.execute(select(LedgerAccount.id))).scalars().all())
        for aid in acct_ids:
            proof = await verify_account_ledger_integrity(db, aid)
            assert proof["is_consistent"] is True

        recon = await run_reconciliation(db, triggered_by_user_id=None, window_hours=24)
        assert recon["ledger_integrity"]["is_healthy"] is True
        assert recon["ledger_integrity"]["currency_totals"]["INR"]["is_balanced"] is True
        assert recon["ledger_integrity"]["currency_totals"]["USD"]["is_balanced"] is True
        assert recon["ledger_integrity"]["currency_totals"]["JPY"]["is_balanced"] is True
        assert recon["ledger_integrity"]["unbalanced_transaction_count"] == 0
        assert recon["ledger_integrity"]["projection_mismatch_count"] == 0
        assert recon["ledger_integrity"]["negative_user_balance_count"] == 0

    for wid in (inr_wallet_id, usd_wallet_id, jpy_wallet_id):
        v = await client.get(
            f"/api/v1/wallets/{wid}/verify-ledger",
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert v.status_code == 200
        assert v.json()["all_accounts_consistent"] is True


@pytest.mark.asyncio
async def test_fx_bidirectional_concurrent_swaps_deadlock_free(client: AsyncClient):
    """10 concurrent INR->USD and 10 concurrent USD->INR swaps commit atomically with zero DB deadlocks."""
    reg = await register_and_login(
        client,
        email="fx.concurrent@nexora.dev",
        phone="+919860000102",
        full_name="Concurrent FX User",
        currency="INR",
    )
    tok = reg["access_token"]
    inr_wallet_id = reg["default_wallet_id"]

    usd_resp = await client.post(
        "/api/v1/wallets",
        headers={"Authorization": f"Bearer {tok}"},
        json={"currency": "USD", "label": "USD Concurrent"},
    )
    assert usd_resp.status_code == 201
    usd_wallet_id = usd_resp.json()["id"]

    await fund_wallet_instant(client, token=tok, amount_minor=5_000_000, currency="INR", wallet_id=inr_wallet_id)
    await fund_wallet_instant(client, token=tok, amount_minor=100_000, currency="USD", wallet_id=usd_wallet_id)

    # Raise limits cleanly so 20 swaps don't trip step-up/daily cap during contention test
    lim = await client.put(
        f"/api/v1/wallets/{inr_wallet_id}/limits",
        headers={"Authorization": f"Bearer {tok}"},
        json={
            "per_transaction_limit_minor": 10_000_000,
            "daily_limit_minor": 50_000_000,
            "monthly_limit_minor": 200_000_000,
            "require_step_up_above_minor": 10_000_000,
        },
    )
    assert lim.status_code == 200
    lim2 = await client.put(
        f"/api/v1/wallets/{usd_wallet_id}/limits",
        headers={"Authorization": f"Bearer {tok}"},
        json={
            "per_transaction_limit_minor": 10_000_000,
            "daily_limit_minor": 50_000_000,
            "monthly_limit_minor": 200_000_000,
            "require_step_up_above_minor": 10_000_000,
        },
    )
    assert lim2.status_code == 200

    async def swap_inr_to_usd() -> int:
        r = await client.post(
            "/api/v1/fx/convert",
            headers={"Authorization": f"Bearer {tok}", "Idempotency-Key": str(uuid.uuid4())},
            json={
                "source_wallet_id": inr_wallet_id,
                "destination_wallet_id": usd_wallet_id,
                "gross_source_minor": 100_000,
            },
        )
        return r.status_code

    async def swap_usd_to_inr() -> int:
        r = await client.post(
            "/api/v1/fx/convert",
            headers={"Authorization": f"Bearer {tok}", "Idempotency-Key": str(uuid.uuid4())},
            json={
                "source_wallet_id": usd_wallet_id,
                "destination_wallet_id": inr_wallet_id,
                "gross_source_minor": 2_000,
            },
        )
        return r.status_code

    results = await asyncio.gather(*([swap_inr_to_usd() for _ in range(10)] + [swap_usd_to_inr() for _ in range(10)]))
    assert all(code == 201 for code in results), results

    inr_calc = calculate_fx_conversion(source_currency="INR", target_currency="USD", gross_source_minor=100_000)
    usd_calc = calculate_fx_conversion(source_currency="USD", target_currency="INR", gross_source_minor=2_000)

    wallets_resp = await client.get("/api/v1/wallets", headers={"Authorization": f"Bearer {tok}"})
    by_id = {w["id"]: w for w in wallets_resp.json()["items"]}
    assert by_id[inr_wallet_id]["available_balance_minor"] == 5_000_000 - (10 * 100_000) + (10 * usd_calc.target_amount_minor)
    assert by_id[usd_wallet_id]["available_balance_minor"] == 100_000 - (10 * 2_000) + (10 * inr_calc.target_amount_minor)


@pytest.mark.asyncio
async def test_fx_quote_expiry_and_daily_spending_limit_enforced(client: AsyncClient):
    """Expired FX quotes return 409 FX_QUOTE_EXPIRED and daily spending limits block excessive FX swaps."""
    reg = await register_and_login(
        client,
        email="fx.limits@nexora.dev",
        phone="+919860000103",
        full_name="FX Limits",
        currency="INR",
    )
    tok = reg["access_token"]
    inr_wallet_id = reg["default_wallet_id"]
    await fund_wallet_instant(client, token=tok, amount_minor=1_000_000, currency="INR", wallet_id=inr_wallet_id)

    usd_resp = await client.post(
        "/api/v1/wallets",
        headers={"Authorization": f"Bearer {tok}"},
        json={"currency": "USD", "label": "USD Limits"},
    )
    usd_wallet_id = usd_resp.json()["id"]

    q_resp = await client.post(
        "/api/v1/fx/quote",
        headers={"Authorization": f"Bearer {tok}"},
        json={"source_currency": "INR", "target_currency": "USD", "gross_source_minor": 50_000},
    )
    assert q_resp.status_code == 201
    quote_id = q_resp.json()["id"]

    # Force quote expiry in DB
    factory = get_session_factory()
    async with factory() as db:
        q = await db.get(FxQuote, uuid.UUID(quote_id))
        assert q is not None
        q.expires_at = datetime.now(UTC) - timedelta(seconds=5)
        await db.commit()

    exp_resp = await client.post(
        "/api/v1/fx/convert",
        headers={"Authorization": f"Bearer {tok}", "Idempotency-Key": str(uuid.uuid4())},
        json={
            "source_wallet_id": inr_wallet_id,
            "destination_wallet_id": usd_wallet_id,
            "gross_source_minor": 50_000,
            "quote_id": quote_id,
        },
    )
    assert exp_resp.status_code == 409
    assert exp_resp.json()["error"]["code"] == "FX_QUOTE_EXPIRED"

    # Configure tight daily limit of ₹100.00 (10,000 paise) and attempt ₹150.00 FX conversion
    await client.put(
        f"/api/v1/wallets/{inr_wallet_id}/limits",
        headers={"Authorization": f"Bearer {tok}"},
        json={
            "per_transaction_limit_minor": 10_000,
            "daily_limit_minor": 10_000,
            "monthly_limit_minor": 50_000,
            "require_step_up_above_minor": 50_000,
        },
    )
    limit_resp = await client.post(
        "/api/v1/fx/convert",
        headers={"Authorization": f"Bearer {tok}", "Idempotency-Key": str(uuid.uuid4())},
        json={
            "source_wallet_id": inr_wallet_id,
            "destination_wallet_id": usd_wallet_id,
            "gross_source_minor": 15_000,
        },
    )
    assert limit_resp.status_code == 403
    assert limit_resp.json()["error"]["code"] == "RISK_REJECT"
    assert "PER_TRANSACTION_LIMIT_EXCEEDED" in limit_resp.json()["error"]["details"]["reason_codes"]


@pytest.mark.asyncio
async def test_beneficiaries_lifecycle_and_transfer_integration(client: AsyncClient):
    """Trusted beneficiaries CRUD, duplicate/self guards, favorite updates, and P2P last_paid_at updates."""
    sender = await register_and_login(
        client,
        email="ben.sender@nexora.dev",
        phone="+919860000104",
        full_name="Beneficiary Sender",
    )
    recip = await register_and_login(
        client,
        email="ben.recip@nexora.dev",
        phone="+919860000105",
        full_name="Beneficiary Recip",
    )
    s_tok = sender["access_token"]
    await fund_wallet_instant(
        client, token=s_tok, amount_minor=100_000, currency="INR", wallet_id=sender["default_wallet_id"]
    )

    self_add = await client.post(
        "/api/v1/contacts",
        headers={"Authorization": f"Bearer {s_tok}"},
        json={"email": "ben.sender@nexora.dev"},
    )
    assert self_add.status_code == 422

    add_resp = await client.post(
        "/api/v1/contacts",
        headers={"Authorization": f"Bearer {s_tok}"},
        json={"email": "ben.recip@nexora.dev", "nickname": "Rent Landlord", "is_favorite": False},
    )
    assert add_resp.status_code == 201, add_resp.text
    ben_id = add_resp.json()["id"]

    dup_resp = await client.post(
        "/api/v1/contacts",
        headers={"Authorization": f"Bearer {s_tok}"},
        json={"email": "ben.recip@nexora.dev"},
    )
    assert dup_resp.status_code == 409

    patch_resp = await client.patch(
        f"/api/v1/contacts/{ben_id}",
        headers={"Authorization": f"Bearer {s_tok}"},
        json={"is_favorite": True, "nickname": "Preferred Payee"},
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["is_favorite"] is True

    tx_resp = await client.post(
        "/api/v1/transfers",
        headers={"Authorization": f"Bearer {s_tok}", "Idempotency-Key": str(uuid.uuid4())},
        json={"recipient_id": recip["user"]["id"], "amount_minor": 25_000, "currency": "INR"},
    )
    assert tx_resp.status_code == 201

    list_resp = await client.get("/api/v1/contacts", headers={"Authorization": f"Bearer {s_tok}"})
    assert list_resp.status_code == 200
    items = list_resp.json()["items"]
    assert len(items) == 1
    assert items[0]["nickname"] == "Preferred Payee"
    assert items[0]["last_paid_at"] is not None

    del_resp = await client.delete(f"/api/v1/contacts/{ben_id}", headers={"Authorization": f"Bearer {s_tok}"})
    assert del_resp.status_code == 200
    list_after = await client.get("/api/v1/contacts", headers={"Authorization": f"Bearer {s_tok}"})
    assert list_after.json()["items"] == []


@pytest.mark.asyncio
async def test_cashflow_portfolio_and_merchant_payment_link_lookup(client: AsyncClient):
    """Analytics cashflow/portfolio, QR payment link lookup, settlement history, and transaction posting batches."""
    user = await register_and_login(
        client,
        email="analytics.owner@nexora.dev",
        phone="+919860000106",
        full_name="Analytics Owner",
    )
    tok = user["access_token"]
    w_inr = user["default_wallet_id"]
    await fund_wallet_instant(client, token=tok, amount_minor=500_000, currency="INR", wallet_id=w_inr)

    usd_resp = await client.post(
        "/api/v1/wallets",
        headers={"Authorization": f"Bearer {tok}"},
        json={"currency": "USD", "label": "USD Store"},
    )
    assert usd_resp.status_code == 201
    await fund_wallet_instant(
        client, token=tok, amount_minor=10_000, currency="USD", wallet_id=usd_resp.json()["id"]
    )

    m_resp = await client.post(
        "/api/v1/merchants",
        headers={"Authorization": f"Bearer {tok}"},
        json={"business_name": "Starlight Roasters", "category": "FOOD_DINING", "currency": "INR"},
    )
    assert m_resp.status_code == 201
    merch_id = m_resp.json()["id"]

    qr_resp = await client.post(
        f"/api/v1/merchants/{merch_id}/payment-links",
        headers={"Authorization": f"Bearer {tok}"},
        json={"amount_minor": 45_000, "currency": "INR", "description": "Matcha Combo"},
    )
    assert qr_resp.status_code == 201
    mpl_ref = qr_resp.json()["reference"]

    lookup = await client.get(
        f"/api/v1/merchants/payment-links/{mpl_ref}",
        headers={"Authorization": f"Bearer {tok}"},
    )
    assert lookup.status_code == 200
    assert lookup.json()["business_name"] == "Starlight Roasters"
    assert lookup.json()["amount_minor"] == 45_000

    missing_lookup = await client.get(
        "/api/v1/merchants/payment-links/MPL-DOESNOTEXIST",
        headers={"Authorization": f"Bearer {tok}"},
    )
    assert missing_lookup.status_code == 404

    # Customer B pays Merchant -> Merchant settles payout -> check settlement history + posting_batches detail
    customer = await register_and_login(
        client,
        email="qr.buyer@nexora.dev",
        phone="+919860000107",
        full_name="QR Buyer",
    )
    b_tok = customer["access_token"]
    await fund_wallet_instant(client, token=b_tok, amount_minor=200_000, currency="INR")
    pay = await client.post(
        "/api/v1/merchant-payments",
        headers={"Authorization": f"Bearer {b_tok}", "Idempotency-Key": str(uuid.uuid4())},
        json={"payment_link_reference": mpl_ref},
    )
    assert pay.status_code == 201
    pay_tx_id = pay.json()["transaction_id"]

    detail = await client.get(f"/api/v1/transactions/{pay_tx_id}", headers={"Authorization": f"Bearer {b_tok}"})
    assert detail.status_code == 200
    assert detail.json()["posting_batches"][0]["posting_phase"] == "PAYMENT"

    settle = await client.post(
        f"/api/v1/merchants/{merch_id}/settlements",
        headers={"Authorization": f"Bearer {tok}", "Idempotency-Key": str(uuid.uuid4())},
        json={"amount_minor": 45_000},
    )
    assert settle.status_code == 201

    st_list = await client.get(
        f"/api/v1/merchants/{merch_id}/settlements",
        headers={"Authorization": f"Bearer {tok}"},
    )
    assert st_list.status_code == 200
    assert len(st_list.json()["items"]) == 1

    portfolio = await client.get(
        "/api/v1/analytics/portfolio?base_currency=INR",
        headers={"Authorization": f"Bearer {tok}"},
    )
    assert portfolio.status_code == 200
    assert portfolio.json()["total_portfolio_minor"] > 500_000

    cashflow = await client.get(
        "/api/v1/analytics/cashflow?currency=INR&days=14",
        headers={"Authorization": f"Bearer {tok}"},
    )
    assert cashflow.status_code == 200
    assert len(cashflow.json()["series"]) == 14
    assert cashflow.json()["total_inflow_minor"] >= 500_000


@pytest.mark.asyncio
async def test_non_empty_pre_0005_upgrade_to_0006_succeeds(prepare_database: None):
    """Simulate upgrading a real populated 0002 database through 0003->0004->0005->0006 with existing ledger_entries."""
    import os
    import subprocess
    import sys

    import psycopg
    from sqlalchemy.engine import make_url

    from nexora.core.config import get_settings

    settings = get_settings()
    base_sync_url = make_url(settings.database_sync_url)
    scratch_db = f"nexora_nonempty_{uuid.uuid4().hex[:10]}"
    admin_conninfo = base_sync_url.set(database="postgres").render_as_string(hide_password=False).replace(
        "postgresql+psycopg://", "postgresql://", 1
    )
    with psycopg.connect(admin_conninfo, autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{scratch_db}"')

    mig_sync_url = base_sync_url.set(database=scratch_db).render_as_string(hide_password=False)
    mig_async_url = make_url(settings.database_url).set(database=scratch_db).render_as_string(hide_password=False)
    backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    env = os.environ.copy()
    env["DATABASE_URL"] = mig_async_url
    env["DATABASE_SYNC_URL"] = mig_sync_url
    alembic_exe = os.path.join(os.path.dirname(sys.executable), "alembic.exe" if os.name == "nt" else "alembic")
    alembic_cmd = [alembic_exe] if os.path.exists(alembic_exe) else [sys.executable, "-m", "alembic"]

    try:
        # 1. Start at historical revision 0002 (where trg_immutable_ledger_entries is already active)
        subprocess.run([*alembic_cmd, "upgrade", "0002_hardening_invariants"], cwd=backend_dir, env=env, check=True)

        # 2. Populate realistic pre-0005 ledger transaction + 2 ledger_entries
        mig_conninfo = mig_sync_url.replace("postgresql+psycopg://", "postgresql://", 1)
        with psycopg.connect(mig_conninfo) as conn:
            uid = str(uuid.uuid4())
            w_id = str(uuid.uuid4())
            sys_aid = str(uuid.uuid4())
            usr_aid = str(uuid.uuid4())
            tx_id = str(uuid.uuid4())
            now = datetime.now(UTC)

            conn.execute(
                "INSERT INTO users (id, email, phone, full_name, role, status, email_verified, phone_verified, failed_login_attempts, created_at, updated_at) "
                "VALUES (%s, %s, %s, %s, 'CUSTOMER', 'ACTIVE', true, true, 0, %s, %s)",
                (uid, f"legacy_{uid[:6]}@nexora.dev", f"+9199{uid[:8]}", "Legacy User", now, now),
            )
            conn.execute(
                "INSERT INTO wallets (id, wallet_reference, user_id, currency, label, is_default, status, created_at, updated_at) "
                "VALUES (%s, %s, %s, 'INR', 'Primary', true, 'ACTIVE', %s, %s)",
                (w_id, f"WLT-{uid[:8].upper()}", uid, now, now),
            )
            conn.execute(
                "INSERT INTO ledger_accounts (id, account_code, wallet_id, account_type, accounting_category, normal_balance, currency, is_system, allow_negative, created_at) "
                "VALUES (%s, %s, NULL, 'SYSTEM_EXTERNAL_FUNDING', 'ASSET', 'DEBIT', 'INR', true, true, %s)",
                (sys_aid, f"SYSTEM_EXTERNAL_FUNDING:INR:S0:{sys_aid[:6]}", now),
            )
            conn.execute(
                "INSERT INTO ledger_accounts (id, account_code, wallet_id, account_type, accounting_category, normal_balance, currency, is_system, allow_negative, created_at) "
                "VALUES (%s, %s, %s, 'WALLET_AVAILABLE', 'LIABILITY', 'CREDIT', 'INR', false, false, %s)",
                (usr_aid, f"WALLET_AVAILABLE:{w_id}", w_id, now),
            )
            conn.execute(
                "INSERT INTO wallet_balances (account_id, wallet_id, currency, balance_minor, version, updated_at) VALUES (%s, NULL, 'INR', 50000, 1, %s)",
                (sys_aid, now),
            )
            conn.execute(
                "INSERT INTO wallet_balances (account_id, wallet_id, currency, balance_minor, version, updated_at) VALUES (%s, %s, 'INR', 50000, 1, %s)",
                (usr_aid, w_id, now),
            )
            conn.execute(
                "INSERT INTO ledger_transactions (id, reference, tx_type, status, currency, amount_minor, fee_minor, refunded_amount_minor, initiator_user_id, destination_wallet_id, category, metadata_json, created_at, updated_at, completed_at) "
                "VALUES (%s, %s, 'FUNDING', 'SUCCEEDED', 'INR', 50000, 0, 0, %s, %s, 'FUNDING', '{}'::jsonb, %s, %s, %s)",
                (tx_id, f"FUN-LEGACY-{tx_id[:6].upper()}", uid, w_id, now, now, now),
            )
            conn.execute(
                "INSERT INTO ledger_entries (id, transaction_id, account_id, entry_type, amount_minor, currency, balance_after_minor, description, created_at) "
                "VALUES (%s, %s, %s, 'DEBIT', 50000, 'INR', 50000, 'Legacy debit', %s)",
                (str(uuid.uuid4()), tx_id, sys_aid, now),
            )
            conn.execute(
                "INSERT INTO ledger_entries (id, transaction_id, account_id, entry_type, amount_minor, currency, balance_after_minor, description, created_at) "
                "VALUES (%s, %s, %s, 'CREDIT', 50000, 'INR', 50000, 'Legacy credit', %s)",
                (str(uuid.uuid4()), tx_id, usr_aid, now),
            )
            conn.commit()

        # 3. Upgrade populated database all the way to head (0003->0004->0005->0006)
        subprocess.run([*alembic_cmd, "upgrade", "head"], cwd=backend_dir, env=env, check=True)

        # 4. Verify backfilled posting_batch_id & re-armed immutability trigger on ledger_entries
        with psycopg.connect(mig_conninfo) as conn:
            null_batches = conn.execute("SELECT COUNT(*) FROM ledger_entries WHERE posting_batch_id IS NULL").fetchone()
            assert null_batches is not None and null_batches[0] == 0
            # Prove trigger trg_immutable_ledger_entries was cleanly re-enabled
            with pytest.raises(psycopg.errors.RaiseException):
                conn.execute("UPDATE ledger_entries SET amount_minor = 1")
                conn.commit()
    finally:
        with psycopg.connect(admin_conninfo, autocommit=True) as conn:
            conn.execute(
                f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '{scratch_db}' AND pid <> pg_backend_pid()"
            )
            conn.execute(f'DROP DATABASE IF EXISTS "{scratch_db}"')
