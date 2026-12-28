"""Pytest fixtures for real PostgreSQL 18 + FastAPI ASGI integration and concurrency tests."""
import os
import socket
import subprocess
import tempfile
import time
import uuid
from collections.abc import AsyncGenerator

import pytest_asyncio
from alembic.config import Config as AlembicConfig
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from alembic import command

_test_db_url = os.environ.get("TEST_DATABASE_URL")
if _test_db_url:
    os.environ["DATABASE_URL"] = _test_db_url
    if "DATABASE_SYNC_URL" not in os.environ:
        os.environ["DATABASE_SYNC_URL"] = _test_db_url.replace("+asyncpg", "+psycopg", 1)

os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("ENABLE_DEV_OTP_ECHO", "true")
os.environ.setdefault("ENABLE_BACKGROUND_WORKERS", "false")
os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+asyncpg://nexora@127.0.0.1:55433/nexora_wallet",
)
os.environ.setdefault(
    "DATABASE_SYNC_URL",
    "postgresql+psycopg://nexora@127.0.0.1:55433/nexora_wallet",
)

from nexora.core.config import get_settings  # noqa: E402
from nexora.core.database import (  # noqa: E402
    Base,
    configure_database,
    dispose_database,
    get_engine,
    get_session_factory,
)
from nexora.core.rate_limit import rate_limiter  # noqa: E402
from nexora.main import create_app  # noqa: E402


def _port_open(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.4)
        return s.connect_ex((host, port)) == 0


def _pg_bin_dir() -> str | None:
    import shutil

    custom_bin = os.getenv("NEXORA_PG_BIN")
    pg_exe = shutil.which("postgres")
    pg_bin = custom_bin or (os.path.dirname(pg_exe) if pg_exe else None) or r"C:\Program Files\PostgreSQL\18\bin"
    if not os.path.exists(os.path.join(pg_bin, "postgres.exe" if os.name == "nt" else "postgres")):
        return None
    return pg_bin


def _pg_pytest_dir() -> str:
    return os.path.join(tempfile.gettempdir(), "nexora_pg18_pytest")


def _ensure_local_postgres_running() -> subprocess.Popen | None:
    """Ensure local PostgreSQL 18 instance is running unless TEST_DATABASE_URL/CI is set."""
    if os.getenv("CI") == "true" or os.getenv("TEST_DATABASE_URL"):
        return None

    pg_bin = _pg_bin_dir()
    if pg_bin is None:
        return None
    pg_sock = _pg_pytest_dir()
    os.makedirs(pg_sock, exist_ok=True)
    pg_dir = os.path.join(pg_sock, "pgdata")
    pg_log = os.path.join(pg_sock, "pg_pytest.log")

    proc: subprocess.Popen | None = None
    if not _port_open("127.0.0.1", 55433):
        if not os.path.exists(pg_dir):
            subprocess.run(
                [os.path.join(pg_bin, "initdb.exe"), "-D", pg_dir, "-U", "nexora", "--auth=trust", "--encoding=UTF8"],
                check=True,
            )
        log_fp = open(pg_log, "a", encoding="utf-8")
        proc = subprocess.Popen(
            [os.path.join(pg_bin, "postgres.exe"), "-D", pg_dir, "-p", "55433", "-k", pg_sock],
            stdout=log_fp,
            stderr=subprocess.STDOUT,
        )

    ready = False
    for _ in range(400):
        rc = subprocess.run(
            [os.path.join(pg_bin, "pg_isready.exe"), "-h", "127.0.0.1", "-p", "55433", "-U", "nexora"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ).returncode
        if rc == 0:
            ready = True
            break
        time.sleep(0.25)
    if not ready:
        raise RuntimeError("Local PostgreSQL test instance on port 55433 failed to become ready in time.")

    exists_rc = subprocess.run(
        [
            os.path.join(pg_bin, "psql.exe"),
            "-h",
            "127.0.0.1",
            "-p",
            "55433",
            "-U",
            "nexora",
            "-d",
            "postgres",
            "-tAc",
            "SELECT 1 FROM pg_database WHERE datname='nexora_wallet'",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    if exists_rc.stdout.strip() != "1":
        subprocess.run(
            [os.path.join(pg_bin, "createdb.exe"), "-h", "127.0.0.1", "-p", "55433", "-U", "nexora", "nexora_wallet"],
            check=True,
        )
    return proc


@pytest_asyncio.fixture(scope="session")
async def prepare_database() -> AsyncGenerator[None, None]:
    pg_proc = _ensure_local_postgres_running()
    settings = get_settings()
    configure_database(settings.database_url)
    engine = get_engine()
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS pgcrypto"))
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS \"uuid-ossp\""))

    backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    alembic_cfg = AlembicConfig(os.path.join(backend_dir, "alembic.ini"))
    alembic_cfg.set_main_option("script_location", os.path.join(backend_dir, "alembic"))
    # Ensure env.py resolves current test database URL rather than container defaults
    os.environ["DATABASE_URL"] = settings.database_url
    os.environ["DATABASE_SYNC_URL"] = settings.database_sync_url
    command.upgrade(alembic_cfg, "head")
    try:
        yield
    finally:
        await dispose_database()
        if pg_proc is not None:
            pg_bin = _pg_bin_dir()
            pg_dir = os.path.join(_pg_pytest_dir(), "pgdata")
            if pg_bin is not None:
                pg_ctl = os.path.join(pg_bin, "pg_ctl.exe" if os.name == "nt" else "pg_ctl")
                if os.path.exists(pg_ctl) and os.path.exists(pg_dir):
                    subprocess.run(
                        [pg_ctl, "-D", pg_dir, "stop", "-m", "fast"],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=15,
                    )
            if pg_proc.poll() is None:
                pg_proc.terminate()
                try:
                    pg_proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    pg_proc.kill()


@pytest_asyncio.fixture
async def clean_db(prepare_database: None) -> AsyncGenerator[None, None]:
    factory = get_session_factory()
    async with factory() as session:
        table_names = [t.name for t in reversed(Base.metadata.sorted_tables)]
        if table_names:
            joined = ", ".join(table_names)
            await session.execute(text("ALTER TABLE ledger_entries DISABLE TRIGGER trg_no_truncate_ledger_entries"))
            await session.execute(text("ALTER TABLE ledger_posting_batches DISABLE TRIGGER trg_no_truncate_posting_batches"))
            await session.execute(text("ALTER TABLE ledger_transactions DISABLE TRIGGER trg_no_truncate_ledger_transactions"))
            await session.execute(text("ALTER TABLE audit_logs DISABLE TRIGGER trg_no_truncate_audit_logs"))
            await session.execute(text("ALTER TABLE wallet_balances DISABLE TRIGGER trg_protect_wallet_balances_projection"))
            await session.execute(text("ALTER TABLE wallet_balances DISABLE TRIGGER trg_no_truncate_wallet_balances"))
            await session.execute(text(f"TRUNCATE TABLE {joined} RESTART IDENTITY CASCADE"))
            await session.execute(text("ALTER TABLE wallet_balances ENABLE TRIGGER trg_no_truncate_wallet_balances"))
            await session.execute(text("ALTER TABLE wallet_balances ENABLE TRIGGER trg_protect_wallet_balances_projection"))
            await session.execute(text("ALTER TABLE audit_logs ENABLE TRIGGER trg_no_truncate_audit_logs"))
            await session.execute(text("ALTER TABLE ledger_transactions ENABLE TRIGGER trg_no_truncate_ledger_transactions"))
            await session.execute(text("ALTER TABLE ledger_posting_batches ENABLE TRIGGER trg_no_truncate_posting_batches"))
            await session.execute(text("ALTER TABLE ledger_entries ENABLE TRIGGER trg_no_truncate_ledger_entries"))
            await session.commit()
    rate_limiter._local_windows.clear()
    rate_limiter._local_ws_tickets.clear()
    if rate_limiter._redis is not None:
        keys = await rate_limiter._redis.keys("nexora:*")
        if keys:
            await rate_limiter._redis.delete(*keys)
    yield


@pytest_asyncio.fixture
async def client(clean_db: None) -> AsyncGenerator[AsyncClient, None]:
    app = create_app()
    transport = ASGITransport(app=app)
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
            yield ac


async def register_and_login(
    client: AsyncClient,
    *,
    email: str,
    phone: str,
    full_name: str,
    password: str = "StrongPass@123",
    currency: str = "INR",
) -> dict:
    resp = await client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "phone": phone,
            "full_name": full_name,
            "password": password,
            "currency": currency,
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


async def fund_wallet_instant(
    client: AsyncClient,
    *,
    token: str,
    amount_minor: int,
    currency: str = "INR",
    wallet_id: str | None = None,
    sim_mode: str = "SUCCESS",
) -> dict:
    body: dict = {
        "amount_minor": amount_minor,
        "currency": currency,
        "method_type": "BANK_ACCOUNT",
        "sim_mode": sim_mode,
    }
    if wallet_id:
        body["wallet_id"] = wallet_id
    resp = await client.post(
        "/api/v1/funding",
        headers={
            "Authorization": f"Bearer {token}",
            "Idempotency-Key": str(uuid.uuid4()),
        },
        json=body,
    )
    assert resp.status_code == 201, resp.text
    return resp.json()
