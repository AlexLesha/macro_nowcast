"""
MarketData.app 3-Year Historical Options Backfill Script (macro_nowcast backend)
Universe: Expanded Commodities (Precious Metals, Industrial Metals, Energy, Ags/Softs) & FX Proxies

Drop this file into: backend/scripts/backfill_commodities_fx_options.py
Run from the macro_nowcast project root (uses your existing backend/.env or .env & DB):
    backend\\.venv\\Scripts\\python.exe backend/scripts/backfill_commodities_fx_options.py

Features:
- Auto-wires into macro_nowcast's backend (`backend/.env` or `.env`, `app.db.engine` & `SessionLocal`).
- Quota-aware: Reads `x-api-ratelimit-remaining` & `x-api-ratelimit-consumed` headers and stops
  cleanly before exceeding `--daily-credit-budget` (default: 90,000 of 100,000 daily credits).
- Resumable: Skips `(ticker, trade_date)` pairs already persisted in the database.
- Compact by default: Computes daily GEX, Vanna, Charm, 25D Skew, IV30, and Top-40 Strike Ladder JSON
  (~5 KB/ticker-day). Pass `--store-raw` to also persist filtered individual contract rows.
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import os
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests
from sqlalchemy import (
    Column,
    Date,
    DateTime,
    Float,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    select,
)
from sqlalchemy.orm import DeclarativeBase, sessionmaker

# ---------------------------------------------------------------------------
# 0. Wire into macro_nowcast/backend environment & .env automatically
# ---------------------------------------------------------------------------
SCRIPT_DIR = Path(__file__).resolve().parent
BACKEND_DIR = SCRIPT_DIR.parent  # macro_nowcast/backend
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

try:
    from dotenv import load_dotenv

    for env_candidate in (BACKEND_DIR / ".env", BACKEND_DIR.parent / ".env"):
        if env_candidate.exists():
            load_dotenv(env_candidate, override=False)
except ImportError:
    pass

# Try reusing macro_nowcast's configured SQLAlchemy engine
BACKEND_ENGINE = None
BACKEND_SESSION_FACTORY = None
try:
    from app.db import engine as _BackendEngine

    BACKEND_ENGINE = _BackendEngine
    BACKEND_SESSION_FACTORY = sessionmaker(
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
        bind=_BackendEngine,
    )
except Exception:
    pass

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("options_backfill")

# ---------------------------------------------------------------------------
# 1. Expanded Commodities & FX Universe (US-Listed Options Supported by MarketData.app)
# ---------------------------------------------------------------------------
COMMODITIES_AND_FX_UNIVERSE: Dict[str, List[str]] = {
    # Precious Metals
    "precious_metals": ["GLD", "SLV", "GDX", "SIL", "PPLT"],
    # Industrial Metals & Mining / Uranium
    "industrial_metals": ["COPX", "CPER", "XME", "URA"],
    # Energy (Crude, NatGas, E&P, Oil Services)
    "energy": ["USO", "UNG", "XOP", "OIH"],
    # Agriculture & Softs (Broad Ag Basket + Single-Commodity Grains & Sugar)
    "ags_and_softs": ["DBA", "CORN", "WEAT", "SOYB", "CANE"],
    # Broad Commodity Basket
    "broad_commodities": ["DBC", "PDBC"],
    # FX Proxies (UUP is highest options liquidity; FX* pairs are thinner)
    "fx_proxies": ["UUP", "FXE", "FXY", "FXB", "FXA", "FXC"],
}

ALL_TICKERS: List[str] = [
    ticker for group in COMMODITIES_AND_FX_UNIVERSE.values() for ticker in group
]

API_BASE = "https://api.marketdata.app/v1/options/chain"


# ---------------------------------------------------------------------------
# 2. Database Models (SQLAlchemy — Works on macro_nowcast PostgreSQL & SQLite)
# ---------------------------------------------------------------------------
class Base(DeclarativeBase):
    pass


class OptionsBackfillDailySummary(Base):
    __tablename__ = "options_backfill_daily_summary"
    __table_args__ = (
        UniqueConstraint("ticker", "trade_date", name="uq_backfill_summary_ticker_date"),
        Index("ix_backfill_summary_ticker_date", "ticker", "trade_date"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    ticker = Column(String(16), nullable=False)
    asset_group = Column(String(32), nullable=False)
    trade_date = Column(Date, nullable=False)
    spot_price = Column(Float, nullable=True)
    contract_count = Column(Integer, nullable=False, default=0)
    total_oi = Column(Integer, nullable=False, default=0)
    total_volume = Column(Integer, nullable=False, default=0)
    net_gex_m = Column(Float, nullable=True)
    vanna_m = Column(Float, nullable=True)
    charm_m = Column(Float, nullable=True)
    oi_call_wall = Column(Float, nullable=True)
    oi_put_wall = Column(Float, nullable=True)
    gamma_flip = Column(Float, nullable=True)
    iv_30d = Column(Float, nullable=True)
    skew_25d_30d = Column(Float, nullable=True)
    strike_ladder_json = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class OptionsBackfillRawContract(Base):
    __tablename__ = "options_backfill_raw_contracts"
    __table_args__ = (
        UniqueConstraint("option_symbol", "trade_date", name="uq_raw_symbol_date"),
        Index("ix_raw_ticker_date", "ticker", "trade_date"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    ticker = Column(String(16), nullable=False)
    trade_date = Column(Date, nullable=False)
    option_symbol = Column(String(40), nullable=False)
    expiration = Column(Date, nullable=False)
    dte = Column(Integer, nullable=False)
    side = Column(String(4), nullable=False)
    strike = Column(Float, nullable=False)
    bid = Column(Float, nullable=True)
    ask = Column(Float, nullable=True)
    mid = Column(Float, nullable=True)
    volume = Column(Integer, nullable=True)
    open_interest = Column(Integer, nullable=True)
    iv = Column(Float, nullable=True)
    delta = Column(Float, nullable=True)
    gamma = Column(Float, nullable=True)
    theta = Column(Float, nullable=True)
    vega = Column(Float, nullable=True)
    underlying_price = Column(Float, nullable=True)


# ---------------------------------------------------------------------------
# 3. Math & Dealer Positioning Helpers (GEX, Vanna, Charm, 25D Skew)
# ---------------------------------------------------------------------------
def _norm_pdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)


def _compute_vanna_charm_bs(
    spot: float, strike: float, t_years: float, iv: float, side: str, r: float = 0.045
) -> Tuple[float, float]:
    """Approximate Black-Scholes Vanna and Charm per share (1-day / 1-vol-pt)."""
    if spot <= 0 or strike <= 0 or t_years <= 1e-4 or iv <= 1e-4:
        return 0.0, 0.0
    sqrt_t = math.sqrt(t_years)
    d1 = (math.log(spot / strike) + (r + 0.5 * iv * iv) * t_years) / (iv * sqrt_t)
    d2 = d1 - iv * sqrt_t
    pdf_d1 = _norm_pdf(d1)
    vanna = -pdf_d1 * d2 / iv
    charm = -pdf_d1 * (2.0 * r * t_years - d2 * iv * sqrt_t) / (2.0 * t_years * iv * sqrt_t)
    return vanna, charm


def summarize_chain(
    ticker: str, asset_group: str, trade_date: date, payload: Dict[str, Any]
) -> Tuple[OptionsBackfillDailySummary, List[Dict[str, Any]]]:
    """Convert MarketData.app chain JSON into a compact summary + Top-40 strike ladder."""
    symbols = payload.get("optionSymbol") or []
    n = len(symbols)
    if n == 0:
        return (
            OptionsBackfillDailySummary(
                ticker=ticker,
                asset_group=asset_group,
                trade_date=trade_date,
                contract_count=0,
            ),
            [],
        )

    strikes = payload.get("strike", [])
    sides = payload.get("side", [])
    dtes = payload.get("dte", [])
    ois = payload.get("openInterest", [])
    vols = payload.get("volume", [])
    ivs = payload.get("iv", [])
    deltas = payload.get("delta", [])
    gammas = payload.get("gamma", [])
    thetas = payload.get("theta", [])
    vegas = payload.get("vega", [])
    bids = payload.get("bid", [])
    asks = payload.get("ask", [])
    mids = payload.get("mid", [])
    expirations = payload.get("expiration", [])
    u_prices = payload.get("underlyingPrice", [])

    spot = next((float(p) for p in u_prices if p is not None and p > 0), None)
    total_oi = 0
    total_vol = 0
    net_gex = 0.0
    net_vanna = 0.0
    net_charm = 0.0

    by_strike: Dict[float, Dict[str, float]] = {}
    iv_30d_samples: List[float] = []
    call_25d_ivs: List[float] = []
    put_25d_ivs: List[float] = []
    raw_rows: List[Dict[str, Any]] = []

    for i in range(n):
        strike = float(strikes[i])
        side = str(sides[i]).lower()
        dte = int(dtes[i] or 0)
        oi = int(ois[i] or 0)
        vol = int(vols[i] or 0)
        iv = float(ivs[i]) if ivs[i] is not None else 0.0
        delta = float(deltas[i]) if deltas[i] is not None else 0.0
        gamma = float(gammas[i]) if gammas[i] is not None else 0.0

        total_oi += oi
        total_vol += vol

        sign = 1.0 if side == "call" else -1.0
        s_ref = spot or strike
        gex_val = sign * gamma * oi * 100.0 * (s_ref * s_ref) * 0.01 / 1e6
        net_gex += gex_val

        t_years = max(dte, 1) / 365.0
        vanna_u, charm_u = _compute_vanna_charm_bs(s_ref, strike, t_years, iv, side)
        vanna_val = sign * vanna_u * oi * 100.0 * s_ref * 0.01 / 1e6
        charm_val = sign * charm_u * oi * 100.0 * s_ref / 365.0 / 1e6
        net_vanna += vanna_val
        net_charm += charm_val

        bucket = by_strike.setdefault(
            strike,
            {"strike": strike, "call_gex_m": 0.0, "put_gex_m": 0.0, "net_gex_m": 0.0, "oi": 0, "vol": 0},
        )
        if side == "call":
            bucket["call_gex_m"] += gex_val
        else:
            bucket["put_gex_m"] += gex_val
        bucket["net_gex_m"] += gex_val
        bucket["oi"] += oi
        bucket["vol"] += vol

        if 20 <= dte <= 40 and iv > 0:
            if abs(abs(delta) - 0.50) <= 0.10:
                iv_30d_samples.append(iv * 100.0)
            if side == "call" and 0.20 <= delta <= 0.30:
                call_25d_ivs.append(iv * 100.0)
            if side == "put" and -0.30 <= delta <= -0.20:
                put_25d_ivs.append(iv * 100.0)

        exp_ts = expirations[i]
        exp_date = datetime.fromtimestamp(exp_ts, tz=timezone.utc).date() if isinstance(exp_ts, (int, float)) else trade_date
        raw_rows.append(
            {
                "ticker": ticker,
                "trade_date": trade_date,
                "option_symbol": symbols[i],
                "expiration": exp_date,
                "dte": dte,
                "side": side,
                "strike": strike,
                "bid": bids[i],
                "ask": asks[i],
                "mid": mids[i],
                "volume": vol,
                "open_interest": oi,
                "iv": ivs[i],
                "delta": deltas[i],
                "gamma": gammas[i],
                "theta": thetas[i] if i < len(thetas) else None,
                "vega": vegas[i] if i < len(vegas) else None,
                "underlying_price": u_prices[i] if i < len(u_prices) else spot,
            }
        )

    ladder = sorted(by_strike.values(), key=lambda x: x["strike"])
    oi_call_wall = max(ladder, key=lambda x: x["call_gex_m"])["strike"] if ladder else None
    oi_put_wall = min(ladder, key=lambda x: x["put_gex_m"])["strike"] if ladder else None

    gamma_flip = None
    if spot and len(ladder) >= 2:
        sorted_near = sorted(ladder, key=lambda x: abs(x["strike"] - spot))
        for idx in range(len(ladder) - 1):
            a, b = ladder[idx], ladder[idx + 1]
            if (a["net_gex_m"] <= 0 <= b["net_gex_m"]) or (a["net_gex_m"] >= 0 >= b["net_gex_m"]):
                gamma_flip = round((a["strike"] + b["strike"]) / 2.0, 2)
                break
        if gamma_flip is None and sorted_near:
            gamma_flip = sorted_near[0]["strike"]

    top40_ladder = sorted(ladder, key=lambda x: abs(x["strike"] - (spot or 0.0)))[:40]
    top40_ladder.sort(key=lambda x: x["strike"])

    iv_30d = round(sum(iv_30d_samples) / len(iv_30d_samples), 2) if iv_30d_samples else None
    skew_25d = (
        round((sum(put_25d_ivs) / len(put_25d_ivs)) - (sum(call_25d_ivs) / len(call_25d_ivs)), 2)
        if put_25d_ivs and call_25d_ivs
        else None
    )

    summary = OptionsBackfillDailySummary(
        ticker=ticker,
        asset_group=asset_group,
        trade_date=trade_date,
        spot_price=round(spot, 4) if spot else None,
        contract_count=n,
        total_oi=total_oi,
        total_volume=total_vol,
        net_gex_m=round(net_gex, 4),
        vanna_m=round(net_vanna, 4),
        charm_m=round(net_charm, 4),
        oi_call_wall=oi_call_wall,
        oi_put_wall=oi_put_wall,
        gamma_flip=gamma_flip,
        iv_30d=iv_30d,
        skew_25d_30d=skew_25d,
        strike_ladder_json=json.dumps(top40_ladder),
    )
    return summary, raw_rows


# ---------------------------------------------------------------------------
# 4. Trading Calendar & API Fetch Loop
# ---------------------------------------------------------------------------
def get_trading_weekdays(years: int) -> List[date]:
    end_dt = date.today() - timedelta(days=1)
    start_dt = end_dt - timedelta(days=365 * years)
    days: List[date] = []
    cur = end_dt
    while cur >= start_dt:
        if cur.weekday() < 5:
            days.append(cur)
        cur -= timedelta(days=1)
    return days


def find_group(ticker: str) -> str:
    for grp, members in COMMODITIES_AND_FX_UNIVERSE.items():
        if ticker in members:
            return grp
    return "custom"


def _resolve_token() -> Optional[str]:
    for key in ("MARKETDATA_API_TOKEN", "MARKETDATA_TOKEN", "MARKET_DATA_TOKEN"):
        val = os.getenv(key)
        if val:
            return val.strip()
    return None


def _safe_int(val: Any, default: Optional[int] = None) -> Optional[int]:
    if val is None:
        return default
    try:
        s = str(val).strip()
        if not s:
            return default
        return int(s)
    except (TypeError, ValueError):
        return default


def _resolve_db() -> Tuple[Any, Any, str]:
    if BACKEND_ENGINE is not None and BACKEND_SESSION_FACTORY is not None:
        url = BACKEND_ENGINE.url
        host = url.host or "local"
        database = url.database or "db"
        label = f"app.db ({url.drivername} @ {host}/{database})"
        return BACKEND_ENGINE, BACKEND_SESSION_FACTORY, label
    db_url = os.getenv("DATABASE_URL", f"sqlite:///{BACKEND_DIR / 'macro_nowcast.db'}")
    engine = create_engine(db_url, future=True)
    SessionFactory = sessionmaker(bind=engine, expire_on_commit=False)
    return engine, SessionFactory, db_url.split("@")[-1]


def run_backfill(
    tickers: List[str],
    years: int,
    daily_credit_budget: int,
    store_raw: bool,
    dry_run: bool,
    dte_range: str,
    strike_limit: int,
) -> None:
    token = _resolve_token()
    if not token and not dry_run:
        raise RuntimeError(
            "MarketData.app token not found. Set MARKETDATA_API_TOKEN or MARKETDATA_TOKEN in backend/.env or .env."
        )

    engine, SessionFactory, db_label = _resolve_db()
    Base.metadata.create_all(engine)

    weekdays = get_trading_weekdays(years)
    logger.info(
        "Starting backfill | tickers=%d | lookback_weekdays=%d | budget=%d | store_raw=%s | db=%s",
        len(tickers),
        len(weekdays),
        daily_credit_budget,
        store_raw,
        db_label,
    )

    session_http = requests.Session()
    session_http.headers.update({"Accept": "application/json"})
    if token:
        session_http.headers.update({"Authorization": f"Bearer {token}"})

    credits_used_run = 0

    with SessionFactory() as db:
        for ticker in tickers:
            group = find_group(ticker)
            existing_dates = set(
                db.scalars(
                    select(OptionsBackfillDailySummary.trade_date).where(
                        OptionsBackfillDailySummary.ticker == ticker
                    )
                ).all()
            )
            pending_dates = [d for d in weekdays if d not in existing_dates]
            logger.info(
                "[%s] (%s) %d pending dates (%d already in DB)",
                ticker,
                group,
                len(pending_dates),
                len(existing_dates),
            )

            if dry_run:
                continue

            for dt in pending_dates:
                if credits_used_run >= daily_credit_budget:
                    logger.warning(
                        "Reached daily credit budget (%d). Stopping cleanly; re-run tomorrow to resume.",
                        daily_credit_budget,
                    )
                    return

                url = f"{API_BASE}/{ticker}/"
                params = {
                    "date": dt.isoformat(),
                    "dte": dte_range,
                    "strikeLimit": strike_limit,
                }
                try:
                    resp = session_http.get(url, params=params, timeout=30)
                except requests.RequestException as exc:
                    logger.warning("[%s %s] Request error: %s", ticker, dt, exc)
                    time.sleep(1.0)
                    continue

                consumed = _safe_int(resp.headers.get("x-api-ratelimit-consumed"), 1) or 1
                remaining = _safe_int(resp.headers.get("x-api-ratelimit-remaining"), None)
                credits_used_run += consumed

                if resp.status_code == 429:
                    logger.error("HTTP 429 Rate limit reached (remaining=%s). Stopping cleanly.", remaining)
                    return
                if resp.status_code == 404:
                    db.add(
                        OptionsBackfillDailySummary(
                            ticker=ticker, asset_group=group, trade_date=dt, contract_count=0
                        )
                    )
                    db.commit()
                    continue
                if resp.status_code == 402:
                    body_preview = resp.text[:240]
                    logger.warning("[%s %s] HTTP 402: %s", ticker, dt, body_preview)
                    if "fully-closed" in body_preview.lower() or "latest available" in body_preview.lower():
                        continue
                    logger.warning(
                        "[%s] Reached MarketData.app plan historical lookback limit at %s; moving to next ticker.",
                        ticker,
                        dt,
                    )
                    break
                if resp.status_code not in (200, 203):
                    logger.warning("[%s %s] HTTP %s: %s", ticker, dt, resp.status_code, resp.text[:200])
                    time.sleep(0.5)
                    continue

                data = resp.json()
                if data.get("s") != "ok":
                    db.add(
                        OptionsBackfillDailySummary(
                            ticker=ticker, asset_group=group, trade_date=dt, contract_count=0
                        )
                    )
                    db.commit()
                    continue

                summary, raw_rows = summarize_chain(ticker, group, dt, data)
                db.add(summary)

                if store_raw and raw_rows:
                    db.bulk_insert_mappings(OptionsBackfillRawContract, raw_rows)

                db.commit()
                logger.info(
                    "[%s %s] contracts=%d spot=%s netGEX=%sM | credits_used=%d (api_rem=%s)",
                    ticker,
                    dt,
                    summary.contract_count,
                    summary.spot_price,
                    summary.net_gex_m,
                    credits_used_run,
                    remaining,
                )
                time.sleep(0.05)

                if remaining is not None and remaining < 500:
                    logger.warning("API remaining credits low (%s). Stopping cleanly.", remaining)
                    return


def main() -> None:
    parser = argparse.ArgumentParser(description="Backfill Commodities & FX Options into macro_nowcast DB")
    parser.add_argument("--years", type=int, default=3, help="Years of history to backfill (default: 3)")
    parser.add_argument("--tickers", type=str, default="", help="Comma-separated tickers (default: full Commodities & FX list)")
    parser.add_argument("--daily-credit-budget", type=int, default=90000, help="Max API credits per run (default: 90000)")
    parser.add_argument("--dte-range", type=str, default="0-90", help="DTE filter (default: 0-90)")
    parser.add_argument("--strike-limit", type=int, default=40, help="Max strikes around spot per expiry (default: 40)")
    parser.add_argument("--store-raw", action="store_true", help="Also store individual filtered contract rows")
    parser.add_argument("--dry-run", action="store_true", help="Show pending date counts without calling API")
    args = parser.parse_args()

    tickers = [t.strip().upper() for t in args.tickers.split(",") if t.strip()] if args.tickers else ALL_TICKERS
    run_backfill(
        tickers=tickers,
        years=args.years,
        daily_credit_budget=args.daily_credit_budget,
        store_raw=args.store_raw,
        dry_run=args.dry_run,
        dte_range=args.dte_range,
        strike_limit=args.strike_limit,
    )


if __name__ == "__main__":
    main()