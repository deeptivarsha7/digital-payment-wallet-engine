"""Integration tests for Alembic migration parity and second-audit security & ledger fixes."""

import asyncio
import os
import subprocess
import sys
import time
import uuid
from unittest.mock import AsyncMock, patch

import pyotp
import pytest
from httpx import AsyncClient
from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from nexora.core.config import get_settings
from nexora.core.database import get_session_factory
from nexora.core.enums import EntryType, PostingPhase, TransactionStatus, TransactionType
from nexora.core.exceptions import LedgerInvariantError, ValidationError
from nexora.core.money import parse_major_to_minor
from nexora.core.security import decrypt_mfa_secret
from nexora.modules.account.models import LedgerAccount, WalletBalance
from nexora.modules.auth.models import UserCredential, UserSession
from nexora.modules.ledger.models import LedgerEntry, LedgerPostingBatch, LedgerTransaction
from nexora.modules.ledger.service import (
    LedgerLeg,
    ensure_system_accounts,
    get_wallet_accounts,
    post_double_entry_transaction,
)
from nexora.modules.limits.models import TransactionLimit
from nexora.modules.outbox.worker import handle_event_idempotently
from nexora.modules.risk.models import RiskAssessment
from nexora.modules.wallet.models import Wallet
from tests.conftest import fund_wallet_instant, register_and_login


@pytest.mark.asyncio
async def test_alembic_clean_database_upgrade_downgrade_and_runtime_schema(prepare_database: None):
    """Run real `alembic upgrade head -> downgrade base -> upgrade head` on a brand-new empty DB without create_all."""
    settings = get_settings()
    base_async_url = make_url(settings.database_url)
    base_sync_url = make_url(settings.database_sync_url)

    scratch_db = f"nexora_mig_{uuid.uuid4().hex[:10]}"
    admin_sync_url = base_sync_url.set(database="postgres")

    import psycopg

    admin_conninfo = admin_sync_url.render_as_string(hide_password=False).replace("postgresql+psycopg://", "postgresql://", 1)
    with psycopg.connect(admin_conninfo, autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{scratch_db}"')

    mig_sync_url = base_sync_url.set(database=scratch_db).render_as_string(hide_password=False)
    mig_async_url = base_async_url.set(database=scratch_db).render_as_string(hide_password=False)

    backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    env = os.environ.copy()
    env["DATABASE_URL"] = mig_async_url
    env["DATABASE_SYNC_URL"] = mig_sync_url
    alembic_exe = os.path.join(os.path.dirname(sys.executable), "alembic.exe" if os.name == "nt" else "alembic")
    alembic_cmd = [alembic_exe] if os.path.exists(alembic_exe) else [sys.executable, "-m", "alembic"]

    try:
        subprocess.run([*alembic_cmd, "upgrade", "head"], cwd=backend_dir, env=env, check=True)
        subprocess.run([*alembic_cmd, "downgrade", "base"], cwd=backend_dir, env=env, check=True)
        subprocess.run([*alembic_cmd, "upgrade", "head"], cwd=backend_dir, env=env, check=True)

        iso_engine = create_async_engine(mig_async_url, pool_pre_ping=True)
        iso_factory = async_sessionmaker(bind=iso_engine, class_=AsyncSession, expire_on_commit=False)
        try:
            async with iso_factory() as s:
                connames = set(
                    (
                        await s.execute(
                            text(
                                "SELECT conname FROM pg_constraint WHERE conname IN "
                                "('fk_wb_account_currency','uq_ledger_account_id_currency',"
                                "'chk_ledger_acct_category_normal_map','fk_ledger_entries_posting_batch')"
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                assert {
                    "fk_wb_account_currency",
                    "uq_ledger_account_id_currency",
                    "chk_ledger_acct_category_normal_map",
                    "fk_ledger_entries_posting_batch",
                }.issubset(connames)

                idxnames = set(
                    (
                        await s.execute(
                            text(
                                "SELECT indexname FROM pg_indexes WHERE indexname IN "
                                "('uq_open_dispute_per_tx','uq_open_recon_discrepancy',"
                                "'uq_active_hold_per_tx','uq_posting_batch_withdrawal_terminal',"
                                "'uq_posting_batch_single_phase')"
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                assert {
                    "uq_open_dispute_per_tx",
                    "uq_open_recon_discrepancy",
                    "uq_active_hold_per_tx",
                    "uq_posting_batch_withdrawal_terminal",
                    "uq_posting_batch_single_phase",
                    "idx_beneficiaries_user_fav",
                    "idx_fx_conversions_user_created",
                }.issubset(idxnames | {
                    r for r in (
                        await s.execute(
                            text(
                                "SELECT indexname FROM pg_indexes WHERE indexname IN "
                                "('idx_beneficiaries_user_fav','idx_fx_conversions_user_created')"
                            )
                        )
                    )
                    .scalars()
                    .all()
                })
        finally:
            await iso_engine.dispose()
    finally:
        with psycopg.connect(admin_conninfo, autocommit=True) as conn:
            conn.execute(
                f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '{scratch_db}' AND pid <> pg_backend_pid()"
            )
            conn.execute(f'DROP DATABASE IF EXISTS "{scratch_db}"')


@pytest.mark.asyncio
async def test_money_rejects_non_finite_decimals():
    for bad in ("NaN", "nan", "Infinity", "-Infinity", "inf"):
        with pytest.raises(ValidationError):
            parse_major_to_minor(bad, "INR")


@pytest.mark.asyncio
async def test_posting_template_and_db_trigger_reject_header_leg_mismatch(client: AsyncClient):
    user = await register_and_login(
        client,
        email="headercheck@nexora.dev",
        phone="+919820000101",
        full_name="Header Check User",
    )
    await fund_wallet_instant(client, token=user["access_token"], amount_minor=100_00)
    w_id = uuid.UUID(user["default_wallet_id"])

    factory = get_session_factory()
    async with factory() as db:
        sys_accts = await ensure_system_accounts(db, "INR")
        ext_fund = next(iter(sys_accts.values()))
        acct_avail, _ = await get_wallet_accounts(db, w_id)

        # 1. Domain PostingTemplate blocks balanced legs whose sum differs from transaction amount_minor
        with pytest.raises(LedgerInvariantError, match="header principal"):
            await post_double_entry_transaction(
                db,
                tx_type=TransactionType.FUNDING,
                status=TransactionStatus.SUCCEEDED,
                currency="INR",
                amount_minor=100_00,
                legs=[
                    LedgerLeg(account_id=ext_fund.id, entry_type=EntryType.DEBIT, amount_minor=50_00, description="d"),
                    LedgerLeg(account_id=acct_avail.id, entry_type=EntryType.CREDIT, amount_minor=50_00, description="c"),
                ],
                initiator_user_id=uuid.UUID(user["user"]["id"]),
                destination_wallet_id=w_id,
            )
        await db.rollback()

    # 2. Direct SQL bypassing app service is still blocked by fn_verify_balanced_ledger_tx trigger
    async with factory() as db:
        sys_accts = await ensure_system_accounts(db, "INR")
        await db.commit()
    async with factory() as db:
        sys_accts = await ensure_system_accounts(db, "INR")
        ext_fund = next(iter(sys_accts.values()))
        acct_avail, _ = await get_wallet_accounts(db, w_id)
        tx = LedgerTransaction(
            reference=f"RAW-{uuid.uuid4().hex[:8]}",
            tx_type=TransactionType.FUNDING.value,
            status=TransactionStatus.SUCCEEDED.value,
            currency="INR",
            amount_minor=100_00,
            fee_minor=0,
            initiator_user_id=uuid.UUID(user["user"]["id"]),
            destination_wallet_id=w_id,
        )
        db.add(tx)
        await db.flush()
        batch = LedgerPostingBatch(
            transaction_id=tx.id,
            posting_phase=PostingPhase.CREDIT.value,
            batch_sequence=1,
            principal_minor=100_00,
            fee_minor=0,
            currency="INR",
            operation_reference=f"RAWOP-{uuid.uuid4().hex[:8]}",
        )
        db.add(batch)
        await db.flush()
        db.add(
            LedgerEntry(
                transaction_id=tx.id,
                posting_batch_id=batch.id,
                account_id=ext_fund.id,
                entry_type=EntryType.DEBIT.value,
                amount_minor=50_00,
                currency="INR",
                balance_after_minor=0,
            )
        )
        db.add(
            LedgerEntry(
                transaction_id=tx.id,
                posting_batch_id=batch.id,
                account_id=acct_avail.id,
                entry_type=EntryType.CREDIT.value,
                amount_minor=50_00,
                currency="INR",
                balance_after_minor=150_00,
            )
        )
        with pytest.raises(DBAPIError, match="must strictly equal batch total"):
            await db.commit()
        await db.rollback()


@pytest.mark.asyncio
async def test_wallet_balance_ownership_trigger_blocks_mismatch(client: AsyncClient):
    u1 = await register_and_login(
        client,
        email="wb1@nexora.dev",
        phone="+919820000102",
        full_name="WB One",
    )
    u2 = await register_and_login(
        client,
        email="wb2@nexora.dev",
        phone="+919820000103",
        full_name="WB Two",
    )
    w1_id = uuid.UUID(u1["default_wallet_id"])
    w2_id = uuid.UUID(u2["default_wallet_id"])

    factory = get_session_factory()
    async with factory() as db:
        acct2 = (
            await db.execute(select(LedgerAccount).where(LedgerAccount.wallet_id == w2_id).limit(1))
        ).scalar_one()
        bad_wb = WalletBalance(
            wallet_id=w1_id,
            account_id=acct2.id,
            currency="INR",
            balance_minor=0,
        )
        db.add(bad_wb)
        with pytest.raises(DBAPIError, match="trusted ledger posting path"):
            await db.flush()
        await db.rollback()

    async with factory() as db:
        acct2 = (
            await db.execute(select(LedgerAccount).where(LedgerAccount.wallet_id == w2_id).limit(1))
        ).scalar_one()
        with pytest.raises(DBAPIError, match="does not match ledger_accounts"):
            await db.execute(
                text("SELECT fn_init_wallet_balance_projection(:aid, :wid, :cu)"),
                {"aid": acct2.id, "wid": w1_id, "cu": "INR"},
            )
        await db.rollback()


@pytest.mark.asyncio
async def test_mfa_step_up_bypass_closed_encrypted_secret_and_password_revokes_other_sessions(client: AsyncClient):
    reg = await register_and_login(
        client,
        email="mfauser@nexora.dev",
        phone="+919820000104",
        full_name="MFA Hardened User",
    )
    tok1 = reg["access_token"]
    user_id = uuid.UUID(reg["user"]["id"])

    # Second independent session
    login2 = await client.post(
        "/api/v1/auth/login",
        json={"email": "mfauser@nexora.dev", "password": "StrongPass@123"},
    )
    assert login2.status_code == 200
    tok2 = login2.json()["access_token"]

    # Setup & enable MFA
    setup_resp = await client.post(
        "/api/v1/auth/mfa/setup",
        headers={"Authorization": f"Bearer {tok1}"},
    )
    assert setup_resp.status_code == 200, setup_resp.text
    plaintext_secret = setup_resp.json()["secret"]

    totp_code = pyotp.TOTP(plaintext_secret).now()
    enable_resp = await client.post(
        "/api/v1/auth/mfa/enable",
        headers={"Authorization": f"Bearer {tok1}"},
        json={"code": totp_code},
    )
    assert enable_resp.status_code == 200, enable_resp.text

    # Stored TOTP secret in PostgreSQL must be encrypted at rest, never plaintext Base32
    factory = get_session_factory()
    async with factory() as db:
        cred = (await db.execute(select(UserCredential).where(UserCredential.user_id == user_id))).scalar_one()
        assert cred.mfa_secret is not None
        assert cred.mfa_secret.startswith("enc:v1:")
        assert cred.mfa_secret != plaintext_secret
        assert decrypt_mfa_secret(cred.mfa_secret) == plaintext_secret

    # Attempting step-up with password ONLY while MFA is enabled must be rejected
    bad_step_up = await client.post(
        "/api/v1/auth/step-up",
        headers={"Authorization": f"Bearer {tok1}"},
        json={"password": "StrongPass@123"},
    )
    assert bad_step_up.status_code == 401
    assert bad_step_up.json()["error"]["code"] == "MFA_REQUIRED_FOR_STEP_UP"

    # Step-up with valid TOTP succeeds
    ok_step_up = await client.post(
        "/api/v1/auth/step-up",
        headers={"Authorization": f"Bearer {tok1}"},
        json={"totp_code": pyotp.TOTP(plaintext_secret).at(int(time.time()) + 30)},
    )
    assert ok_step_up.status_code == 200

    # Password change must revoke other active sessions (`tok2`) while keeping `tok1` active
    chg = await client.post(
        "/api/v1/auth/change-password",
        headers={"Authorization": f"Bearer {tok1}"},
        json={"current_password": "StrongPass@123", "new_password": "NewStrongPass@456"},
    )
    assert chg.status_code == 200

    me_tok2 = await client.get("/api/v1/users/me", headers={"Authorization": f"Bearer {tok2}"})
    assert me_tok2.status_code == 401

    me_tok1 = await client.get("/api/v1/users/me", headers={"Authorization": f"Bearer {tok1}"})
    assert me_tok1.status_code == 200

    # Verify session rows reflect revocation on other sessions
    async with factory() as db:
        sessions = (await db.execute(select(UserSession).where(UserSession.user_id == user_id))).scalars().all()
        assert sum(1 for s in sessions if not s.is_revoked) == 1
        assert sum(1 for s in sessions if s.is_revoked) >= 1


@pytest.mark.asyncio
async def test_rejected_risk_assessment_persists_even_after_tx_rollback(client: AsyncClient):
    sender = await register_and_login(
        client,
        email="riskpersist1@nexora.dev",
        phone="+919820000105",
        full_name="Risk Sender",
    )
    recipient = await register_and_login(
        client,
        email="riskpersist2@nexora.dev",
        phone="+919820000106",
        full_name="Risk Recipient",
    )
    await fund_wallet_instant(client, token=sender["access_token"], amount_minor=5000_00)

    # Lower per-tx and daily limit to 100 INR so 500 INR transfer triggers REJECT cleanly
    factory = get_session_factory()
    async with factory() as db:
        lim = (
            await db.execute(
                select(TransactionLimit).where(TransactionLimit.wallet_id == uuid.UUID(sender["default_wallet_id"]))
            )
        ).scalar_one()
        lim.per_transaction_limit_minor = 100_00
        lim.daily_limit_minor = 100_00
        await db.commit()

    resp = await client.post(
        "/api/v1/transfers",
        headers={
            "Authorization": f"Bearer {sender['access_token']}",
            "Idempotency-Key": str(uuid.uuid4()),
            "X-Request-Id": "req-risk-reject-audit-01",
        },
        json={
            "source_wallet_id": sender["default_wallet_id"],
            "recipient_email": recipient["user"]["email"],
            "amount_minor": 500_00,
            "currency": "INR",
            "description": "Exceeds limit",
        },
    )
    assert resp.status_code in (403, 428), resp.text

    async with factory() as db:
        assessments = (
            await db.execute(
                select(RiskAssessment).where(RiskAssessment.user_id == uuid.UUID(sender["user"]["id"]))
            )
        ).scalars().all()
        rejected = [a for a in assessments if a.decision in ("REJECT", "STEP_UP_REQUIRED")]
        assert len(rejected) >= 1
        assert any(a.metadata_json.get("request_id") == "req-risk-reject-audit-01" for a in rejected)


@pytest.mark.asyncio
async def test_frozen_recipient_concurrent_disputes_and_validation_redaction(client: AsyncClient):
    sender = await register_and_login(
        client,
        email="frozen_s@nexora.dev",
        phone="+919820000107",
        full_name="Frozen Test Sender",
    )
    recipient = await register_and_login(
        client,
        email="frozen_r@nexora.dev",
        phone="+919820000108",
        full_name="Frozen Test Recipient",
    )
    await fund_wallet_instant(client, token=sender["access_token"], amount_minor=1000_00)

    # First succeed on a small transfer so we have a transaction to dispute concurrently
    tx_resp = await client.post(
        "/api/v1/transfers",
        headers={
            "Authorization": f"Bearer {sender['access_token']}",
            "Idempotency-Key": str(uuid.uuid4()),
        },
        json={
            "source_wallet_id": sender["default_wallet_id"],
            "recipient_email": recipient["user"]["email"],
            "amount_minor": 100_00,
            "currency": "INR",
            "description": "Initial OK payment",
        },
    )
    assert tx_resp.status_code == 201, tx_resp.text
    tx_id = tx_resp.json()["transaction_id"]

    # Freeze recipient wallet directly in DB and verify transfer rejection
    factory = get_session_factory()
    async with factory() as db:
        rw = await db.get(Wallet, uuid.UUID(recipient["default_wallet_id"]))
        assert rw is not None
        rw.status = "FROZEN"
        await db.commit()

    frozen_resp = await client.post(
        "/api/v1/transfers",
        headers={
            "Authorization": f"Bearer {sender['access_token']}",
            "Idempotency-Key": str(uuid.uuid4()),
        },
        json={
            "source_wallet_id": sender["default_wallet_id"],
            "recipient_email": recipient["user"]["email"],
            "amount_minor": 50_00,
            "currency": "INR",
            "description": "To frozen recipient",
        },
    )
    assert frozen_resp.status_code == 409
    assert frozen_resp.json()["error"]["code"] == "RECIPIENT_WALLET_UNAVAILABLE"

    # Concurrent duplicate disputes must yield 1x 201 + 1x 409
    d1, d2 = await asyncio.gather(
        client.post(
            "/api/v1/disputes",
            headers={"Authorization": f"Bearer {sender['access_token']}"},
            json={"transaction_id": tx_id, "reason_code": "UNAUTHORIZED", "description": "Concurrent dispute 1"},
        ),
        client.post(
            "/api/v1/disputes",
            headers={"Authorization": f"Bearer {sender['access_token']}"},
            json={"transaction_id": tx_id, "reason_code": "UNAUTHORIZED", "description": "Concurrent dispute 2"},
        ),
    )
    codes = sorted([d1.status_code, d2.status_code])
    assert codes == [201, 409], (d1.text, d2.text)

    # Validation 422 errors must never reflect sensitive input password values
    secret_pw = "abc"
    bad_reg = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "shortpw@nexora.dev",
            "phone": "+919820000109",
            "full_name": "Short PW",
            "password": secret_pw,
        },
    )
    assert bad_reg.status_code == 422
    assert secret_pw not in bad_reg.text
    for err in bad_reg.json()["error"]["details"]["issues"]:
        assert "input" not in err


@pytest.mark.asyncio
async def test_post_commit_ws_suppresses_notifications_on_rollback(client: AsyncClient):
    user = await register_and_login(
        client,
        email="wspostcommit@nexora.dev",
        phone="+919820000110",
        full_name="WS Post Commit",
    )
    factory = get_session_factory()
    ev_id = uuid.uuid4()
    with patch("nexora.modules.outbox.worker.ws_hub.push_to_user", new_callable=AsyncMock) as mock_push:
        async with factory() as db:
            await handle_event_idempotently(
                db,
                event_id=ev_id,
                event_type="TRANSFER_COMPLETED",
                payload={
                    "sender_user_id": user["user"]["id"],
                    "recipient_name": "Nobody",
                    "amount_formatted": "₹10.00",
                    "reference": "TXN-ROLLBACK",
                },
            )
            await db.rollback()
        await asyncio.sleep(0)
        assert mock_push.call_count == 0
