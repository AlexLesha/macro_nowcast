"""
backend/scripts/backfill_marketdata_1y.py
=========================================
Resumable 1-Year (252 trading day) Historical Options Backfill CLI.

Usage:
  python backend/scripts/backfill_marketdata_1y.py --tickers SPY,QQQ,IWM,TLT,HYG,GLD,XLE,NVDA,AAPL,EEM --days 252
  python backend/scripts/backfill_marketdata_1y.py --tickers SPY --days 252 --force
  python backend/scripts/backfill_marketdata_1y.py --tickers SPY,QQQ --days 252 --ohlcv-only
"""

import argparse
import asyncio
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

# Ensure backend/ is importable regardless of working directory
BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = BACKEND_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

for env_file in (BACKEND_DIR / ".env", REPO_DIR / ".env"):
    if env_file.exists():
        load_dotenv(dotenv_path=env_file)

from app.db import init_db
from app.data_clients.marketdata_client import MarketDataClient
from app.quant_engine.options_dual_clock import refresh_options_vol_history
from app.quant_engine.options_replay_engine import (
    BASE_LAYER_TICKERS,
    backfill_ticker_async,
)


async def _run_cli(tickers: list[str], days: int, force: bool, ohlcv_only: bool) -> int:
    print(f"[ReplayBackfill] Initializing database schema & migrations...")
    init_db()
    print(f"[ReplayBackfill] Ensuring OptionsVolHistory (^VIX, ^MOVE, FRED DGS3MO, Inv ETF)...")
    await asyncio.to_thread(refresh_options_vol_history, False)

    if not ohlcv_only and not MarketDataClient.is_configured():
        print(
            "[ReplayBackfill] WARNING: MARKETDATA_API_TOKEN is not set in environment/.env. "
            "Seeding OHLCV + Cash Vol + OPEX calendar + Macro-Vol only."
        )

    for sym in tickers:
        print(f"[ReplayBackfill] Starting {sym} ({days} trading days, skip_existing={not force}, ohlcv_only={ohlcv_only})...")
        res = await backfill_ticker_async(
            sym,
            days=days,
            skip_existing=(not force),
            ohlcv_only=ohlcv_only,
        )
        print(
            f"[ReplayBackfill] {sym}: status={res.get('status')} | "
            f"fetched={res.get('fetched_days')}/{res.get('total_days')} | "
            f"skipped={res.get('skipped_days')} | "
            f"credits_remaining={res.get('credits_remaining')} | "
            f"error={res.get('last_error')}"
        )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Backfill 1Y historical option chains from MarketData.app")
    parser.add_argument(
        "--tickers",
        type=str,
        default=",".join(BASE_LAYER_TICKERS),
        help="Comma-separated list of tickers (default: 10 Base-Layer drivers)",
    )
    parser.add_argument("--days", type=int, default=252, help="Trading days to backfill (default: 252)")
    parser.add_argument("--force", action="store_true", help="Re-fetch days even if MARKETDATA_HIST already exists")
    parser.add_argument("--ohlcv-only", action="store_true", help="Seed OHLCV + Macro-Vol + Postmortem without calling MarketData.app")
    args = parser.parse_args()

    tickers = [t.strip().upper() for t in args.tickers.split(",") if t.strip()]
    if sys.platform.startswith("win"):
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    return asyncio.run(_run_cli(tickers=tickers, days=args.days, force=args.force, ohlcv_only=args.ohlcv_only))


if __name__ == "__main__":
    raise SystemExit(main())
