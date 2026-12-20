"""Convenience local full-stack runner (isolated PostgreSQL 18 cluster + Alembic + Seed + Uvicorn)."""
import glob
import os
import socket
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BACKEND_DIR = os.path.join(ROOT, "backend")
SCRATCH_PG = os.path.join(ROOT, ".local", "pgdata")
PG_PORT = 55432


def _port_open(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.4)
        return s.connect_ex(("127.0.0.1", port)) == 0


def _find_pg_bin() -> str | None:
    candidates = sorted(glob.glob(r"C:\Program Files\PostgreSQL\*\bin"), reverse=True)
    for c in candidates:
        if os.path.exists(os.path.join(c, "postgres.exe")):
            return c
    return None


def main() -> None:
    has_explicit_db = bool(os.getenv("DATABASE_URL")) or os.path.exists(os.path.join(ROOT, ".env")) or os.path.exists(os.path.join(BACKEND_DIR, ".env"))
    started_pg = False
    pg_bin = _find_pg_bin()

    if not has_explicit_db:
        if pg_bin is None:
            print("PostgreSQL binaries not found in C:\\Program Files\\PostgreSQL\\*\\bin; configure DATABASE_URL in .env or run docker compose up.")
            sys.exit(1)

        os.makedirs(os.path.dirname(SCRATCH_PG), exist_ok=True)
        if not os.path.exists(SCRATCH_PG):
            subprocess.run(
                [os.path.join(pg_bin, "initdb.exe"), "-D", SCRATCH_PG, "-U", "nexora", "--auth=trust", "--encoding=UTF8"],
                check=True,
            )

        if not _port_open(PG_PORT):
            pg_log = os.path.join(ROOT, ".local", "postgres.log")
            log_fp = open(pg_log, "a", encoding="utf-8")
            subprocess.Popen(
                [os.path.join(pg_bin, "postgres.exe"), "-D", SCRATCH_PG, "-p", str(PG_PORT)],
                stdout=log_fp,
                stderr=subprocess.STDOUT,
            )
            started_pg = True

        for _ in range(80):
            rc = subprocess.run(
                [os.path.join(pg_bin, "pg_isready.exe"), "-h", "127.0.0.1", "-p", str(PG_PORT), "-U", "nexora"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            ).returncode
            if rc == 0:
                break
            time.sleep(0.15)

        exists_rc = subprocess.run(
            [
                os.path.join(pg_bin, "psql.exe"),
                "-h",
                "127.0.0.1",
                "-p",
                str(PG_PORT),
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
                [os.path.join(pg_bin, "createdb.exe"), "-h", "127.0.0.1", "-p", str(PG_PORT), "-U", "nexora", "nexora_wallet"],
                check=True,
            )

        os.environ["DATABASE_URL"] = f"postgresql+asyncpg://nexora@127.0.0.1:{PG_PORT}/nexora_wallet"
        os.environ["DATABASE_SYNC_URL"] = f"postgresql+psycopg://nexora@127.0.0.1:{PG_PORT}/nexora_wallet"

    env = os.environ.copy()
    env["PYTHONPATH"] = os.path.join(BACKEND_DIR, "src")
    py_exe = os.path.join(BACKEND_DIR, ".venv", "Scripts", "python.exe")
    alembic_exe = os.path.join(BACKEND_DIR, ".venv", "Scripts", "alembic.exe")

    subprocess.run([alembic_exe, "upgrade", "head"], cwd=BACKEND_DIR, env=env, check=True)
    subprocess.run([py_exe, "-m", "nexora.seed"], cwd=BACKEND_DIR, env=env, check=True)

    api_port = int(os.getenv("PORT", "8000"))
    if _port_open(api_port):
        print(f"Port {api_port} is already in use. Stop the existing process or set PORT=8001.")
        sys.exit(1)

    print(f"Starting Nexora Wallet API on http://127.0.0.1:{api_port} (OpenAPI at /docs)")
    sys.path.insert(0, os.path.join(BACKEND_DIR, "src"))
    try:
        import uvicorn

        uvicorn.run("nexora.main:app", host="127.0.0.1", port=api_port)
    except KeyboardInterrupt:
        pass
    finally:
        if started_pg and pg_bin is not None:
            subprocess.run(
                [os.path.join(pg_bin, "pg_ctl.exe"), "-D", SCRATCH_PG, "stop", "-m", "fast"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )


if __name__ == "__main__":
    main()
