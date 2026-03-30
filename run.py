"""
run.py — One-command launcher for the BW Shipping Optimizer POC.

Usage:
    python run.py              # auto-generates data if DB missing, then starts server
    python run.py --reset      # drop & recreate DB + regenerate data, then start
    python run.py --small      # generate only 5,000 shipments (quick test)
    python run.py --data-only  # generate data but don't start server
    python run.py --no-data    # start server without generating data
"""

import subprocess
import sys
import os
from pathlib import Path

ROOT    = Path(__file__).parent
BACKEND = ROOT / "backend"
DB_PATH = BACKEND / "shipping.db"


def run_script(script_name: str, extra_args: list = []):
    result = subprocess.run(
        [sys.executable, str(BACKEND / script_name)] + extra_args,
        cwd=str(BACKEND),
    )
    if result.returncode != 0:
        print(f"\n❌ {script_name} failed (exit code {result.returncode})")
        sys.exit(result.returncode)


def main():
    args = sys.argv[1:]
    reset     = "--reset"     in args
    small     = "--small"     in args
    data_only = "--data-only" in args
    no_data   = "--no-data"   in args

    print("=" * 60)
    print("  BW Shipping Optimizer — POC Launcher")
    print("=" * 60)

    # ── Step 1: (Re)generate data if needed ──────────────────────────────────
    if not no_data:
        if reset and DB_PATH.exists():
            print("\n[1/2] Resetting database…")
            DB_PATH.unlink()

        if not DB_PATH.exists() or reset:
            print("\n[1/2] Generating synthetic shipment data…")
            print("      (this takes ~30-60 seconds for 30,000 shipments)\n")
            gen_args = ["--small"] if small else []
            run_script("generate_data.py", gen_args)
        else:
            size_mb = DB_PATH.stat().st_size / 1_048_576
            print(f"\n[1/2] Database already exists ({size_mb:.1f} MB) — skipping generation.")
            print("      Use --reset to regenerate.\n")
    else:
        print("\n[1/2] Skipping data generation (--no-data).\n")

    if data_only:
        print("Done. DB ready at:", DB_PATH)
        return

    # ── Step 2: Start API server ──────────────────────────────────────────────
    print("[2/2] Starting API server…\n")
    print("  API  →  http://localhost:8000")
    print("  UI   →  http://localhost:8000")
    print("  Docs →  http://localhost:8000/docs")
    print("\n  Press Ctrl+C to stop.\n")
    print("=" * 60)

    os.chdir(str(BACKEND))
    subprocess.run([
        sys.executable, "-m", "uvicorn",
        "main:app",
        "--host", "127.0.0.1",
        "--port", "8000",
        "--reload",
    ])


if __name__ == "__main__":
    main()
