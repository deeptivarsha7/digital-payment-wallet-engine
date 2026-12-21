"""Comprehensive verification for PostgreSQL runtime roles, posting-batch/header immutability, MFA key rotation, durable jobs, WS subprotocols, and fail-closed rate limiting."""

import os
import subprocess
import sys
import time
import uuid
from datetime import UTC, datetime, timedelta

import pyotp
import pytest
from httpx import AsyncClient
from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from nexora.core.config import get_settings
from nexora.core.database import get_session_factory
from nexora.core.db_roles import RUNTIME_ROLE_PRIVILEGE_STATEMENTS
from nexora.core.enums import (
    EntryType,
    LedgerAccountType,
    OutboxStatus,
    PostingPhase,
    TransactionStatus,
    TransactionType,
)
from nexora.core.exceptions import LedgerInvariantError, ServiceUnavailableError
from nexora.core.rate_limit import RateLimiter
from nexora.core.security import decrypt_mfa_secret, encrypt_mfa_secret
from nexora.modules.auth.models import UserCredential, UserSession
from nexora.modules.ledger.invariants import validate_posting_template
from nexora.modules.ledger.models import LedgerPostingBatch, LedgerTransaction
from nexora.modules.ledger.service import (
    LedgerLeg,
    ensure_system_accounts,
    get_wallet_accounts,
    post_double_entry_transaction,
)
from nexora.modules.notification.router import _extract_ws_ticket, _is_ws_session_active
from nexora.modules.outbox.models import OutboxEvent
from nexora.modules.provider_sim.jobs import process_due_scheduled_jobs
from nexora.modules.provider_sim.models import ScheduledJob
from nexora.modules.user.models import User
from tests.conftest import fund_wallet_instant, register_and_login


@pytest.mark.asyncio
async def test_runtime_role_least_privilege_privileges(client: AsyncClient):
    """Connect directly as `nexora_app` and `nexora_readonly` and prove least-privilege DDL/DML bounds."""
    reg = await register_and_login(
        client,
        email="rolecheck@nexora.dev",
        phone="+919830000201",
        full_name="Role Check",
    )
    wallet_id = uuid.UUID(reg["default_wallet_id"])
    user_id = uuid.UUID(reg["user"]["id"])

    settings = get_settings()
    base_url = make_url(settings.database_url)
    app_pass = "test_app_role_pw_2026"
    ro_pass = "test_ro_role_pw_2026"

    factory = get_session_factory()
    async with factory() as db:
        for role_stmt in (
            f"DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='nexora_app') "
            f"THEN CREATE ROLE nexora_app WITH LOGIN NOINHERIT PASSWORD '{app_pass}'; "
            f"ELSE ALTER ROLE nexora_app WITH LOGIN PASSWORD '{app_pass}'; END IF; END $$;",
            f"DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='nexora_readonly') "
            f"THEN CREATE ROLE nexora_readonly WITH LOGIN NOINHERIT PASSWORD '{ro_pass}'; "
            f"ELSE ALTER ROLE nexora_readonly WITH LOGIN PASSWORD '{ro_pass}'; END IF; END $$;",
            f'GRANT CONNECT ON DATABASE "{base_url.database}" TO nexora_app, nexora_readonly;',
        ):
            await db.execute(text(role_stmt))
        for priv_stmt in RUNTIME_ROLE_PRIVILEGE_STATEMENTS:
            await db.execute(text(priv_stmt))
        await db.commit()

    app_url = base_url.set(username="nexora_app", password=app_pass).render_as_string(hide_password=False)
    ro_url = base_url.set(username="nexora_readonly", password=ro_pass).render_as_string(hide_password=False)

    app_engine = create_async_engine(app_url, pool_pre_ping=True)
    ro_engine = create_async_engine(ro_url, pool_pre_ping=True)
    app_factory = async_sessionmaker(bind=app_engine, class_=AsyncSession, expire_on_commit=False)
    ro_factory = async_sessionmaker(bind=ro_engine, class_=AsyncSession, expire_on_commit=False)

    try:
        # 1. `nexora_app` can perform full application ledger write path cleanly
        async with app_factory() as app_db:
            sys_accts = await ensure_system_accounts(app_db, "INR", shard_key=wallet_id)
            avail, _ = await get_wallet_accounts(app_db, wallet_id)
            tx = await post_double_entry_transaction(
                app_db,
                tx_type=TransactionType.FUNDING,
                status=TransactionStatus.SUCCEEDED,
                currency="INR",
                amount_minor=250_00,
                legs=[
                    LedgerLeg(
                        account_id=sys_accts[LedgerAccountType.SYSTEM_EXTERNAL_FUNDING].id,
                        entry_type=EntryType.DEBIT,
                        amount_minor=250_00,
                    ),
                    LedgerLeg(
                        account_id=avail.id,
                        entry_type=EntryType.CREDIT,
                        amount_minor=250_00,
                    ),
                ],
                initiator_user_id=user_id,
                destination_wallet_id=wallet_id,
            )
            await app_db.commit()
            assert tx.amount_minor == 250_00

        # 2. `nexora_app` is blocked at PostgreSQL privilege layer from mutating/deleting/truncating immutable tables
        for forbidden_sql in (
            "UPDATE ledger_entries SET amount_minor = 1",
            "DELETE FROM ledger_entries",
            "TRUNCATE TABLE ledger_entries",
            "UPDATE ledger_posting_batches SET principal_minor = 1",
            "DELETE FROM ledger_posting_batches",
            "DELETE FROM ledger_transactions",
            "UPDATE audit_logs SET action = 'TAMPERED'",
            "DELETE FROM alembic_version",
        ):
            async with app_factory() as app_db:
                with pytest.raises(DBAPIError):
                    await app_db.execute(text(forbidden_sql))
                await app_db.rollback()

        # 3. `nexora_readonly` can query ledger tables & non-secret metadata, but NOT auth secrets or writes
        async with ro_factory() as ro_db:
            cnt = (await ro_db.execute(text("SELECT COUNT(*) FROM ledger_entries"))).scalar_one()
            assert int(cnt) >= 2
            cred_ok = (await ro_db.execute(text("SELECT user_id, mfa_enabled FROM user_credentials LIMIT 1"))).first()
            assert cred_ok is not None
            sess_ok = (await ro_db.execute(text("SELECT id, device_name FROM user_sessions LIMIT 1"))).first()
            assert sess_ok is not None
            for ro_forbidden in (
                "UPDATE users SET full_name = 'NoWrite'",
                "SELECT password_hash FROM user_credentials",
                "SELECT mfa_secret FROM user_credentials",
                "SELECT refresh_token_hash FROM user_sessions",
            ):
                with pytest.raises(DBAPIError):
                    await ro_db.execute(text(ro_forbidden))
                await ro_db.rollback()
    finally:
        await app_engine.dispose()
        await ro_engine.dispose()


@pytest.mark.asyncio
async def test_transaction_header_immutability_and_fsm_trigger(client: AsyncClient):
    sender = await register_and_login(
        client, email="hdr_s@nexora.dev", phone="+919830000202", full_name="Header Sender"
    )
    recipient = await register_and_login(
        client, email="hdr_r@nexora.dev", phone="+919830000203", full_name="Header Recipient"
    )
    await fund_wallet_instant(client, token=sender["access_token"], amount_minor=500_00)

    tr = await client.post(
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
            "description": "Original 100 INR",
        },
    )
    assert tr.status_code == 201
    tx_id = uuid.UUID(tr.json()["transaction_id"])

    factory = get_session_factory()
    # Direct SQL mutations of immutable header identity fields must fail
    for col_stmt in (
        f"UPDATE ledger_transactions SET amount_minor = 99999 WHERE id = '{tx_id}'",
        f"UPDATE ledger_transactions SET fee_minor = 50 WHERE id = '{tx_id}'",
        f"UPDATE ledger_transactions SET currency = 'USD' WHERE id = '{tx_id}'",
        f"UPDATE ledger_transactions SET tx_type = 'FUNDING' WHERE id = '{tx_id}'",
        f"UPDATE ledger_transactions SET source_wallet_id = '{recipient['default_wallet_id']}' WHERE id = '{tx_id}'",
        f"UPDATE ledger_transactions SET status = 'PENDING' WHERE id = '{tx_id}'",
        f"DELETE FROM ledger_transactions WHERE id = '{tx_id}'",
    ):
        async with factory() as db:
            with pytest.raises(DBAPIError):
                await db.execute(text(col_stmt))
                await db.commit()
            await db.rollback()


@pytest.mark.asyncio
async def test_withdrawal_overposting_and_invalid_batch_phases_blocked(client: AsyncClient):
    user = await register_and_login(
        client, email="wdrphase@nexora.dev", phone="+919830000204", full_name="Phase Guard"
    )
    await fund_wallet_instant(client, token=user["access_token"], amount_minor=1000_00)
    w_resp = await client.post(
        "/api/v1/withdrawals",
        headers={
            "Authorization": f"Bearer {user['access_token']}",
            "Idempotency-Key": str(uuid.uuid4()),
        },
        json={"amount_minor": 300_00, "currency": "INR", "sim_mode": "SUCCESS"},
    )
    assert w_resp.status_code == 201
    tx_id = uuid.UUID(w_resp.json()["transaction_id"])

    # 1. Second terminal CAPTURE or RELEASE batch on the settled withdrawal must be rejected
    factory = get_session_factory()
    async with factory() as db:
        db.add(
            LedgerPostingBatch(
                transaction_id=tx_id,
                posting_phase=PostingPhase.RELEASE.value,
                batch_sequence=3,
                principal_minor=300_00,
                fee_minor=0,
                currency="INR",
                operation_reference=f"DUP-{uuid.uuid4().hex[:8]}",
            )
        )
        with pytest.raises(DBAPIError):
            await db.flush()
        await db.rollback()

    # 2. Un-held withdrawal cannot insert CAPTURE directly
    async with factory() as db:
        unheld = LedgerTransaction(
            reference=f"WDR-{uuid.uuid4().hex[:8]}",
            tx_type=TransactionType.WITHDRAWAL.value,
            status=TransactionStatus.PENDING.value,
            currency="INR",
            amount_minor=100_00,
            fee_minor=0,
            source_wallet_id=uuid.UUID(user["default_wallet_id"]),
        )
        db.add(unheld)
        await db.flush()
        db.add(
            LedgerPostingBatch(
                transaction_id=unheld.id,
                posting_phase=PostingPhase.CAPTURE.value,
                batch_sequence=1,
                principal_minor=100_00,
                fee_minor=0,
                currency="INR",
                operation_reference=f"CAP-{uuid.uuid4().hex[:8]}",
            )
        )
        with pytest.raises(DBAPIError, match="requires an initial HOLD batch"):
            await db.flush()
        await db.rollback()

    # 3. Domain PostingTemplate blocks fee_minor mismatch when fee leg omits SYSTEM_FEE_REVENUE
    async with factory() as db:
        w2 = await register_and_login(
            client, email="wdrphase2@nexora.dev", phone="+919830000205", full_name="Phase Guard 2"
        )
        src_avail, _ = await get_wallet_accounts(db, uuid.UUID(user["default_wallet_id"]))
        dst_avail, _ = await get_wallet_accounts(db, uuid.UUID(w2["default_wallet_id"]))
        with pytest.raises(LedgerInvariantError, match="Fee revenue"):
            validate_posting_template(
                tx_type=TransactionType.TRANSFER,
                status=TransactionStatus.SUCCEEDED,
                amount_minor=100_00,
                fee_minor=5_00,
                source_wallet_id=uuid.UUID(user["default_wallet_id"]),
                destination_wallet_id=uuid.UUID(w2["default_wallet_id"]),
                related_transaction_id=None,
                leg_pairs=[
                    (src_avail, EntryType.DEBIT, 105_00),
                    (dst_avail, EntryType.CREDIT, 105_00),
                ],
            )


@pytest.mark.asyncio
async def test_mfa_key_rotation_and_non_destructive_downgrade(client: AsyncClient, monkeypatch: pytest.MonkeyPatch):
    old_key = "old-key-material-32bytes-secret-2025"
    new_key = "new-key-material-32bytes-secret-2026"

    monkeypatch.setenv("MFA_ENCRYPTION_KEY", old_key)
    monkeypatch.setenv("MFA_PREVIOUS_ENCRYPTION_KEY", "")
    get_settings.cache_clear()

    reg = await register_and_login(
        client, email="mfarot@nexora.dev", phone="+919830000206", full_name="MFA Rotation"
    )
    tok = reg["access_token"]
    uid = uuid.UUID(reg["user"]["id"])

    setup = await client.post("/api/v1/auth/mfa/setup", headers={"Authorization": f"Bearer {tok}"})
    assert setup.status_code == 200
    plain_secret = setup.json()["secret"]
    enable = await client.post(
        "/api/v1/auth/mfa/enable",
        headers={"Authorization": f"Bearer {tok}"},
        json={"code": pyotp.TOTP(plain_secret).now()},
    )
    assert enable.status_code == 200

    factory = get_session_factory()
    async with factory() as db:
        cred = await db.get(UserCredential, uid)
        assert cred is not None and cred.mfa_secret is not None
        old_ciphertext = cred.mfa_secret
        assert len(old_ciphertext) > 64

    # Rotate key: primary = new_key, previous = old_key
    monkeypatch.setenv("MFA_ENCRYPTION_KEY", new_key)
    monkeypatch.setenv("MFA_PREVIOUS_ENCRYPTION_KEY", old_key)
    get_settings.cache_clear()

    step_up = await client.post(
        "/api/v1/auth/step-up",
        headers={"Authorization": f"Bearer {tok}"},
        json={"totp_code": pyotp.TOTP(plain_secret).at(int(time.time()) + 30)},
    )
    assert step_up.status_code == 200

    # Stored ciphertext must now be transparently re-encrypted under new_key
    async with factory() as db:
        cred = await db.get(UserCredential, uid)
        assert cred is not None and cred.mfa_secret is not None
        assert cred.mfa_secret != old_ciphertext
        assert decrypt_mfa_secret(cred.mfa_secret) == plain_secret

    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_alembic_downgrade_0004_preserves_encrypted_mfa_data(prepare_database: None):
    """Downgrading from 0005 -> 0004 -> 0003 on a DB holding encrypted MFA data must NOT truncate secrets."""
    settings = get_settings()
    base_sync_url = make_url(settings.database_sync_url)
    scratch_db = f"nexora_mfa_dwg_{uuid.uuid4().hex[:8]}"
    admin_conninfo = base_sync_url.set(database="postgres").render_as_string(hide_password=False).replace(
        "postgresql+psycopg://", "postgresql://", 1
    )
    import psycopg

    with psycopg.connect(admin_conninfo, autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{scratch_db}"')

    mig_sync = base_sync_url.set(database=scratch_db).render_as_string(hide_password=False)
    mig_async = make_url(settings.database_url).set(database=scratch_db).render_as_string(hide_password=False)
    backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    env = os.environ.copy()
    env["DATABASE_URL"] = mig_async
    env["DATABASE_SYNC_URL"] = mig_sync
    alembic_exe = os.path.join(os.path.dirname(sys.executable), "alembic.exe" if os.name == "nt" else "alembic")
    alembic_cmd = [alembic_exe] if os.path.exists(alembic_exe) else [sys.executable, "-m", "alembic"]

    sample_cipher = encrypt_mfa_secret("JBSWY3DPEHPK3PXP")
    assert len(sample_cipher) > 100
    uid = uuid.uuid4()

    try:
        subprocess.run([*alembic_cmd, "upgrade", "head"], cwd=backend_dir, env=env, check=True)
        conn_str = mig_sync.replace("postgresql+psycopg://", "postgresql://", 1)
        with psycopg.connect(conn_str, autocommit=True) as conn:
            conn.execute(
                "INSERT INTO users (id, email, phone, full_name, role, status, email_verified, phone_verified, failed_login_attempts, created_at, updated_at) "
                "VALUES (%s, 'dwg@nexora.dev', '+919900001122', 'Downgrade Safe', 'CUSTOMER', 'ACTIVE', true, true, 0, now(), now())",
                (uid,),
            )
            conn.execute(
                "INSERT INTO user_credentials (user_id, password_hash, mfa_enabled, mfa_secret, updated_at) "
                "VALUES (%s, 'hash', true, %s, now())",
                (uid, sample_cipher),
            )

        subprocess.run([*alembic_cmd, "downgrade", "0003_audit_remediation"], cwd=backend_dir, env=env, check=True)
        with psycopg.connect(conn_str) as conn:
            stored = conn.execute("SELECT mfa_secret FROM user_credentials WHERE user_id = %s", (uid,)).fetchone()[0]
            assert stored == sample_cipher
    finally:
        with psycopg.connect(admin_conninfo, autocommit=True) as conn:
            conn.execute(
                f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '{scratch_db}' AND pid <> pg_backend_pid()"
            )
            conn.execute(f'DROP DATABASE IF EXISTS "{scratch_db}"')


@pytest.mark.asyncio
async def test_durable_scheduled_jobs_delayed_webhooks(client: AsyncClient):
    user = await register_and_login(
        client, email="sched@nexora.dev", phone="+919830000207", full_name="Scheduled Job User"
    )
    f_resp = await client.post(
        "/api/v1/funding",
        headers={
            "Authorization": f"Bearer {user['access_token']}",
            "Idempotency-Key": str(uuid.uuid4()),
        },
        json={"amount_minor": 400_00, "currency": "INR", "sim_mode": "DELAYED"},
    )
    assert f_resp.status_code == 201
    assert f_resp.json()["status"] == "PENDING"

    factory = get_session_factory()
    # Make scheduled job immediately due and execute worker pass
    async with factory() as db:
        job = (
            await db.execute(select(ScheduledJob).where(ScheduledJob.aggregate_id == f_resp.json()["provider_reference"]))
        ).scalar_one()
        assert job.status == "PENDING"
        job.next_attempt_at = datetime.now(UTC) - timedelta(seconds=5)
        await db.commit()

    res = await process_due_scheduled_jobs(limit=10)
    assert res["completed"] == 1

    # Wallet balance must now reflect ₹400.00 settled via durable job webhook
    w_res = await client.get("/api/v1/wallets", headers={"Authorization": f"Bearer {user['access_token']}"})
    assert w_res.status_code == 200
    assert w_res.json()["items"][0]["available_balance_minor"] == 400_00


@pytest.mark.asyncio
async def test_ws_subprotocol_session_revocation_poison_list_and_fail_closed_rl(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
):
    reg = await register_and_login(
        client, email="ws_sec@nexora.dev", phone="+919830000208", full_name="WS Sec"
    )
    uid = uuid.UUID(reg["user"]["id"])

    # 1. Subprotocol extraction parses ticket without query parameters
    class _FakeWS:
        headers = {"sec-websocket-protocol": "nexora.v1, nexora.ticket.abcdef123456"}

    tkt, proto = _extract_ws_ticket(_FakeWS(), None)  # type: ignore[arg-type]
    assert tkt == "abcdef123456"
    assert proto == "nexora.v1"

    # 2. Periodic session revalidation helper rejects revoked sessions immediately
    factory = get_session_factory()
    async with factory() as db:
        sess = (await db.execute(select(UserSession).where(UserSession.user_id == uid))).scalar_one()
        sess_id = sess.id
    assert await _is_ws_session_active(uid, sess_id) is True

    async with factory() as db:
        sess = await db.get(UserSession, sess_id)
        assert sess is not None
        sess.is_revoked = True
        await db.commit()
    assert await _is_ws_session_active(uid, sess_id) is False

    # 3. Admin poison outbox inspection endpoint lists dead-letter events
    async with factory() as db:
        u = await db.get(User, uid)
        assert u is not None
        u.role = "SUPER_ADMIN"
        db.add(
            OutboxEvent(
                aggregate_type="TRANSFER",
                aggregate_id=str(uuid.uuid4()),
                event_type="TRANSFER_COMPLETED",
                topic="nexora.events.transfers",
                partition_key="k1",
                payload={"ok": False},
                status=OutboxStatus.POISON.value,
                retry_count=5,
                last_error="Broker refused event",
            )
        )
        await db.commit()

    admin_login = await client.post(
        "/api/v1/auth/login",
        json={"email": "ws_sec@nexora.dev", "password": "StrongPass@123"},
    )
    poison = await client.get(
        "/api/v1/admin/outbox/poison",
        headers={"Authorization": f"Bearer {admin_login.json()['access_token']}"},
    )
    assert poison.status_code == 200
    assert len(poison.json()["items"]) == 1

    # 4. Fail-closed auth rate limiting refuses silent memory downgrade in production when Redis is down
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("REDIS_ENABLED", "true")
    monkeypatch.setenv("DEBUG", "false")
    monkeypatch.setenv("ENABLE_DEV_OTP_ECHO", "false")
    monkeypatch.setenv("JWT_SECRET_KEY", "prod-jwt-secret-distinct-and-random-32plus-chars-2026")
    monkeypatch.setenv("PROVIDER_WEBHOOK_SECRET", "prod-webhook-secret-distinct-random-32plus-chars-2026")
    monkeypatch.setenv("MFA_ENCRYPTION_KEY", "prod-mfa-encryption-secret-distinct-random-32plus-2026")
    get_settings.cache_clear()

    degraded_rl = RateLimiter()
    with pytest.raises(ServiceUnavailableError):
        await degraded_rl.check_and_increment("auth:login:1.2.3.4", limit=5, fail_closed=True)

    get_settings.cache_clear()
