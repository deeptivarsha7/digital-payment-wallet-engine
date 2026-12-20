"""Async HTTP concurrency & throughput benchmark against FastAPI + PostgreSQL 18."""
import asyncio
import statistics
import time
import uuid

from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from nexora.core.database import Base, configure_database, dispose_database, get_engine
from nexora.core.db_triggers import PG_INVARIANT_STATEMENTS
from nexora.main import create_app
from tests.conftest import _ensure_local_postgres_running, fund_wallet_instant, register_and_login


async def run_benchmark() -> None:
    pg_proc = _ensure_local_postgres_running()
    configure_database("postgresql+asyncpg://nexora@127.0.0.1:55433/nexora_wallet")
    engine = get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
        for stmt in PG_INVARIANT_STATEMENTS:
            await conn.execute(text(stmt))

    app = create_app()
    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://bench") as client:
            ua = await register_and_login(client, email="bench.a@nexora.dev", phone="+919800000001", full_name="Bench A")
            await register_and_login(client, email="bench.b@nexora.dev", phone="+919800000002", full_name="Bench B")
            await fund_wallet_instant(client, token=ua["access_token"], amount_minor=50_000_000)

            # 1. Measure 100 concurrent wallet balance reads
            read_latencies: list[float] = []

            async def _read():
                t0 = time.perf_counter()
                r = await client.get(
                    f"/api/v1/wallets/{ua['default_wallet_id']}/balance",
                    headers={"Authorization": f"Bearer {ua['access_token']}"},
                )
                read_latencies.append((time.perf_counter() - t0) * 1000)
                assert r.status_code == 200

            t_start = time.perf_counter()
            await asyncio.gather(*[_read() for _ in range(100)])
            read_total = time.perf_counter() - t_start

            # 2. Measure 40 concurrent P2P transfers with step-up token
            step = await client.post(
                "/api/v1/auth/step-up",
                headers={"Authorization": f"Bearer {ua['access_token']}"},
                json={"password": "StrongPass@123"},
            )
            step_tok = step.json()["step_up_token"]

            tx_latencies: list[float] = []

            async def _transfer(i: int):
                t0 = time.perf_counter()
                r = await client.post(
                    "/api/v1/transfers",
                    headers={
                        "Authorization": f"Bearer {ua['access_token']}",
                        "Idempotency-Key": f"bench-{i}-{uuid.uuid4()}",
                        "X-Step-Up-Token": step_tok,
                    },
                    json={"recipient_email": "bench.b@nexora.dev", "amount_minor": 1000, "currency": "INR"},
                )
                tx_latencies.append((time.perf_counter() - t0) * 1000)
                assert r.status_code == 201, r.text

            t_tx_start = time.perf_counter()
            await asyncio.gather(*[_transfer(i) for i in range(40)])
            tx_total = time.perf_counter() - t_tx_start

            read_latencies.sort()
            tx_latencies.sort()
            print(f"BALANCE_READS_100: total={read_total:.3f}s tps={100/read_total:.1f} p50={statistics.median(read_latencies):.1f}ms p95={read_latencies[94]:.1f}ms")
            print(f"TRANSFERS_40: total={tx_total:.3f}s tps={40/tx_total:.1f} p50={statistics.median(tx_latencies):.1f}ms p95={tx_latencies[37]:.1f}ms")
    finally:
        await dispose_database()
        if pg_proc is not None:
            pg_proc.terminate()
            pg_proc.wait(timeout=10)


if __name__ == "__main__":
    asyncio.run(run_benchmark())
