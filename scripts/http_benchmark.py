"""Real TCP multi-worker HTTP load benchmark comparing shared-wallet contention vs independent wallets."""

import argparse
import asyncio
import json
import statistics
import time
import uuid

import httpx


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = min(len(sorted_vals) - 1, max(0, int((pct / 100.0) * len(sorted_vals))))
    return sorted_vals[idx]


async def _register_user(client: httpx.AsyncClient, idx: int, run_tag: str) -> dict:
    r = await client.post(
        "/api/v1/auth/register",
        json={
            "email": f"bench.{run_tag}.{idx}@nexora.dev",
            "phone": f"+919860{run_tag[-4:]}{idx:02d}",
            "full_name": f"Bench User {idx}",
            "password": "StrongPass@123",
            "currency": "INR",
        },
    )
    r.raise_for_status()
    return r.json()


async def _fund_user(client: httpx.AsyncClient, token: str, amount_minor: int) -> None:
    r = await client.post(
        "/api/v1/funding",
        headers={"Authorization": f"Bearer {token}", "Idempotency-Key": str(uuid.uuid4())},
        json={"amount_minor": amount_minor, "currency": "INR", "sim_mode": "SUCCESS"},
    )
    r.raise_for_status()


async def _step_up(client: httpx.AsyncClient, token: str) -> str:
    r = await client.post(
        "/api/v1/auth/step-up",
        headers={"Authorization": f"Bearer {token}"},
        json={"password": "StrongPass@123"},
    )
    r.raise_for_status()
    return str(r.json()["step_up_token"])


async def _run_transfer_wave(
    client: httpx.AsyncClient,
    tasks_spec: list[tuple[str, str, str]],
) -> dict:
    latencies: list[float] = []
    ok = 0
    err = 0

    async def _one(token: str, recip_email: str, step_up_tok: str) -> None:
        nonlocal ok, err
        t0 = time.perf_counter()
        try:
            r = await client.post(
                "/api/v1/transfers",
                headers={
                    "Authorization": f"Bearer {token}",
                    "Idempotency-Key": str(uuid.uuid4()),
                    "X-Step-Up-Token": step_up_tok,
                },
                json={
                    "recipient_email": recip_email,
                    "amount_minor": 100_00,
                    "currency": "INR",
                    "description": "TCP HTTP bench transfer",
                },
            )
            if r.status_code == 201:
                ok += 1
            else:
                err += 1
        except Exception:
            err += 1
        finally:
            latencies.append((time.perf_counter() - t0) * 1000.0)

    t_start = time.perf_counter()
    await asyncio.gather(*(_one(tok, rec, su) for tok, rec, su in tasks_spec))
    elapsed = max(0.001, time.perf_counter() - t_start)
    lat_sorted = sorted(latencies)
    return {
        "requests": len(tasks_spec),
        "succeeded": ok,
        "failed": err,
        "elapsed_seconds": round(elapsed, 3),
        "rps": round(len(tasks_spec) / elapsed, 2),
        "p50_ms": round(_percentile(lat_sorted, 50), 2),
        "p95_ms": round(_percentile(lat_sorted, 95), 2),
        "p99_ms": round(_percentile(lat_sorted, 99), 2),
        "mean_ms": round(statistics.mean(lat_sorted), 2),
    }


async def run_benchmark(base_url: str, concurrency_levels: tuple[int, ...] = (1, 10, 50, 100)) -> dict:
    run_tag = uuid.uuid4().hex[:6]
    limits = httpx.Limits(max_connections=150, max_keepalive_connections=50)
    async with httpx.AsyncClient(base_url=base_url, limits=limits, timeout=30.0) as client:
        # Setup 25 independent senders + 1 shared recipient
        recipient = await _register_user(client, 98, run_tag)
        recip_email = recipient["user"]["email"]

        pool_senders: list[tuple[str, str]] = []
        for idx in range(25):
            u = await _register_user(client, idx, run_tag)
            await _fund_user(client, u["access_token"], 5_000_000)
            su = await _step_up(client, u["access_token"])
            pool_senders.append((u["access_token"], su))

        # Baseline read latency
        read_lat: list[float] = []
        t_r0 = time.perf_counter()

        async def _read_one() -> None:
            t0 = time.perf_counter()
            r = await client.get(
                "/api/v1/wallets",
                headers={"Authorization": f"Bearer {pool_senders[0][0]}"},
            )
            r.raise_for_status()
            read_lat.append((time.perf_counter() - t0) * 1000.0)

        await asyncio.gather(*(_read_one() for _ in range(100)))
        read_elapsed = max(0.001, time.perf_counter() - t_r0)
        read_sorted = sorted(read_lat)

        shared_results = {}
        # Use fresh shared sender per wave (< 25/min risk velocity cap) to isolate DB row-lock contention
        for wave_idx, conc in enumerate((1, 10, 24)):
            wave_sender = await _register_user(client, 70 + wave_idx, run_tag)
            await _fund_user(client, wave_sender["access_token"], 5_000_000)
            wave_su = await _step_up(client, wave_sender["access_token"])
            shared_specs = [
                (wave_sender["access_token"], recip_email, wave_su)
                for _ in range(conc)
            ]
            shared_results[str(conc)] = await _run_transfer_wave(client, shared_specs)

        indep_results = {}
        for conc in concurrency_levels:
            indep_specs = [
                (
                    pool_senders[i % len(pool_senders)][0],
                    recip_email,
                    pool_senders[i % len(pool_senders)][1],
                )
                for i in range(conc)
            ]
            indep_results[str(conc)] = await _run_transfer_wave(client, indep_specs)

        return {
            "base_url": base_url,
            "wallet_reads_100": {
                "rps": round(100 / read_elapsed, 2),
                "p50_ms": round(_percentile(read_sorted, 50), 2),
                "p95_ms": round(_percentile(read_sorted, 95), 2),
                "p99_ms": round(_percentile(read_sorted, 99), 2),
            },
            "shared_wallet_transfers": shared_results,
            "independent_wallet_transfers": indep_results,
        }


def main() -> None:
    parser = argparse.ArgumentParser(description="Real HTTP TCP concurrency benchmark against running NexaPay API.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    args = parser.parse_args()
    out = asyncio.run(run_benchmark(args.base_url))
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
