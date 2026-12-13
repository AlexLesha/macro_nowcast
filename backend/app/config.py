"""
backend/app/config.py
Centralized API Key Registry & Multi-Provider Data Failover Hub for MacroPulse Alpha.
Includes registered institutional keys for FRED, Finnhub, Tiingo, Polygon, Groq (Llama 3.3 70B), Gemini, CoinGecko, and EIA.
"""

import os
import io
import time
import logging
from datetime import datetime, timezone
from pathlib import Path
from dotenv import load_dotenv
import httpx
import numpy as np
import pandas as pd
import yfinance as yf
from typing import Dict, Any, List, Optional, Tuple

# Automatically discover and load .env file from backend/ or parent repo root
BASE_DIR = Path(__file__).resolve().parent.parent  # backend/
_env_path = BASE_DIR / ".env"
if not _env_path.exists():
    _env_path = BASE_DIR.parent / ".env"
if _env_path.exists():
    load_dotenv(dotenv_path=_env_path)

DEFAULT_DATABASE_URL = f"sqlite:///{(BASE_DIR / 'macro_pulse.db').as_posix()}"
_raw_db_url = (os.getenv("DATABASE_URL") or DEFAULT_DATABASE_URL).strip()

if _raw_db_url.startswith("sqlite:///."):
    _db_filename = _raw_db_url.split("/")[-1]
    if "macro_nowcast.db" in _db_filename:
        _db_filename = "macro_pulse.db"
    _resolved_db_url = f"sqlite:///{(BASE_DIR / _db_filename).as_posix()}"
elif _raw_db_url.startswith("postgres://"):
    # Render / Heroku legacy alias -> SQLAlchemy psycopg2 driver
    _resolved_db_url = _raw_db_url.replace("postgres://", "postgresql+psycopg2://", 1)
elif _raw_db_url.startswith("postgresql://") and "+psycopg2" not in _raw_db_url and "+asyncpg" not in _raw_db_url:
    # Standardize postgresql:// to use installed psycopg2 driver
    _resolved_db_url = _raw_db_url.replace("postgresql://", "postgresql+psycopg2://", 1)
else:
    _resolved_db_url = _raw_db_url

# Ensure sslmode=require for remote postgres hosts
if "postgres" in _resolved_db_url and "sslmode=" not in _resolved_db_url:
    _delim = "&" if "?" in _resolved_db_url else "?"
    _resolved_db_url = f"{_resolved_db_url}{_delim}sslmode=require"


class Settings:
    PROJECT_NAME: str = "MacroPulse Alpha"
    VERSION: str = "3.0.0"
    APP_NAME: str = "MacroPulse Alpha Engine"
    ENVIRONMENT: str = os.getenv("ENVIRONMENT", "development")
    DEBUG: bool = os.getenv("ENVIRONMENT", "development").strip().lower() != "production"
    PORT: int = int(os.getenv("PORT", "8000"))

    @staticmethod
    def _parse_cors_origins() -> List[str]:
        base = [
            "http://localhost:3000",
            "http://127.0.0.1:3000",
            "http://localhost:8000",
            "http://127.0.0.1:8000",
            "https://macro-nowcast.pages.dev",
            "https://macro-nowcast-wdw2.onrender.com",
        ]
        raw = (os.getenv("CORS_ORIGINS") or "").strip()
        if raw:
            try:
                import json as _json
                parsed = _json.loads(raw)
                if isinstance(parsed, list):
                    base.extend(str(u).strip() for u in parsed if str(u).strip())
            except Exception:
                base.extend(u.strip() for u in raw.split(",") if u.strip())
        return list(dict.fromkeys(base))

    CORS_ORIGINS: List[str] = _parse_cors_origins()

    # 1. Registered Institutional & Cloud API Keys (Loaded from .env / Environment)
    FRED_API_KEY: str = (os.getenv("FRED_API_KEY") or "").strip()
    FINNHUB_API_KEY: str = (os.getenv("FINNHUB_API_KEY") or "").strip()
    TIINGO_API_KEY: str = (os.getenv("TIINGO_API_KEY") or "").strip()
    POLYGON_API_KEY: str = (os.getenv("POLYGON_API_KEY") or "").strip()
    MASSIVE_API_KEY: str = (
        os.getenv("MASSIVE_API_KEY")
        or os.getenv("POLYGON_API_KEY")
        or ""
    ).strip()
    GROQ_API_KEY: str = (os.getenv("GROQ_API_KEY") or "").strip()
    GROQ_MODEL: str = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile").strip()
    GEMINI_API_KEY: str = (
        os.getenv("GEMINI_API_KEY")
        or os.getenv("OPENAI_OR_GEMINI_API_KEY")
        or ""
    ).strip()
    LLM_API_KEY: str = GROQ_API_KEY
    COINGECKO_API_KEY: str = (os.getenv("COINGECKO_API_KEY") or "").strip()
    EIA_API_KEY: str = (os.getenv("EIA_API_KEY") or "").strip()
    ALPHA_API_KEY: str = (os.getenv("ALPHA_API_KEY") or os.getenv("ALPHAVANTAGE_API_KEY") or "").strip()
    MARKETDATA_API_TOKEN: str = (os.getenv("MARKETDATA_API_TOKEN") or "").strip()
    FMP_API_KEY: str = (os.getenv("FMP_API_KEY") or "").strip()
    IBKR_GATEWAY_URL: str = (os.getenv("IBKR_GATEWAY_URL") or "").strip()

    # Email Alert & Cron Notification Dispatcher Settings
    SMTP_HOST: str = os.getenv("SMTP_HOST", "smtp.gmail.com").strip()
    SMTP_PORT: int = int(os.getenv("SMTP_PORT", "587"))
    SMTP_USER: str = (os.getenv("SMTP_USER") or os.getenv("GMAIL_SMTP_USER") or "").strip()
    SMTP_PASSWORD: str = (os.getenv("SMTP_PASSWORD") or os.getenv("GMAIL_SMTP_PASS") or "").strip()
    ALERT_EMAIL_RECIPIENT: str = (os.getenv("ALERT_EMAIL_RECIPIENT") or os.getenv("SMTP_USER") or "").strip()
    RESEND_API_KEY: str = (os.getenv("RESEND_API_KEY") or "").strip()

    DATABASE_URL: str = _resolved_db_url
    REDIS_URL: str = os.getenv("REDIS_URL", "redis://localhost:6379/0")

    # Key FRED series list
    FRED_SERIES: List[str] = [
        "GDPC1", "GDP", "PCEC96", "W875RX1", "CPIAUCSL", "CPILFESL", "CUSR0000SAH1",
        "CORESTICKM159SFRBATL", "CES2023610001", "CES0500000003", "UNDCONTSA", "ICSA", "INDPRO", "PSAVERT", "JTSJOL",
        "CE16OV", "CIVPART", "CP", "Y001RC1Q027SBEA",
        "AMTMUO", "NEWORDER", "PPICRM", "PPIITM", "TLMFGCONS", "TLPWRCONS",
        "CAPUTLG335S", "MNFCTRIRSA", "PCU4831114831115", "PCU484121484121", "ADXDNO", "IPG3344S",
        "WALCL", "WTREGEN", "RRPONTSYD", "WRESBAL", "TOTBKCR", "SOFR", "IORB", "EFFR", "M2SL", "GFDEBTN", "IIPUSNETIQ",
        "DGS2", "DGS5", "DGS10", "DGS30", "DFII5", "DFII10", "T10YIE", "BAMLC0A0CM", "BAMLH0A0HYM2", "BAMLH0A3HYC", "DCOILBRENTEU",
        "WEI", "STLFSI4"
    ]

    CORE_TICKERS: List[str] = [
        "SPY", "QQQ", "IWM", "TLT", "IEF", "SHY", "HYG", "LQD",
        "GLD", "SLV", "USO", "UUP", "FXE", "VIXY", "XLE", "XLF",
        "XLK", "XLV", "XLI", "XLP", "XLU", "XLY", "XLC", "XLB", "VNQ"
    ]

    OPTIONS_TICKERS: List[str] = ["SPY", "QQQ", "IWM", "AAPL", "NVDA", "MSFT", "TSLA"]


settings = Settings()

# In-memory TTL caches to prevent redundant external calls within the same 10-15 minute window
_FRED_SERIES_CACHE: Dict[str, Dict[str, Any]] = {}
_OHLCV_BATCH_CACHE: Dict[str, Dict[str, Any]] = {}


def clear_fred_series_cache() -> None:
    """Clears the in-process FRED series cache (used before/after historical resyncs)."""
    _FRED_SERIES_CACHE.clear()


def _persist_live_fred_series_to_db(series_id: str, s: pd.Series) -> None:
    """Persists live FRED observations to `macro_series` while obeying `historical_policy.py`."""
    if s is None or s.empty:
        return
    try:
        try:
            from app.db import SessionLocal
            from app.db.historical_policy import should_update_existing_row, values_materially_equal
            from app.models.db_models import MacroSeries
        except ImportError:
            from backend.app.db import SessionLocal
            from backend.app.db.historical_policy import should_update_existing_row, values_materially_equal
            from backend.app.models.db_models import MacroSeries

        clean_sid = (series_id or "").strip().upper()
        now_dt = datetime.now(timezone.utc)
        today_d = now_dt.date()
        tail_s = s.dropna().tail(400)
        if tail_s.empty:
            return
        min_dt = pd.Timestamp(tail_s.index[0]).date()

        with SessionLocal() as db:
            existing = {
                r.date: r
                for r in db.query(MacroSeries)
                .filter(MacroSeries.series_id == clean_sid, MacroSeries.date >= min_dt)
                .all()
            }
            changed = 0
            for idx_dt, val in tail_s.items():
                rec_d = pd.Timestamp(idx_dt).date()
                fval = float(val)
                item = existing.get(rec_d)
                if item is not None:
                    if not should_update_existing_row(clean_sid, rec_d, today=today_d, full_historical_resync=False):
                        continue
                    if values_materially_equal(item.value, fval):
                        continue
                    item.value = fval
                    item.updated_at = now_dt
                    changed += 1
                else:
                    db.add(MacroSeries(
                        series_id=clean_sid,
                        source="FRED",
                        date=rec_d,
                        value=fval,
                        updated_at=now_dt,
                    ))
                    changed += 1
            if changed > 0:
                db.commit()
    except Exception as e:
        logging.getLogger("macropulse.config").debug(f"[config] Persist live FRED series notice ({series_id}): {e}")


def fetch_fred_series_live(series_id: str, limit: int = 400, ttl_sec: int = 900, force_network: bool = False) -> pd.Series:
    """
    High-performance macroeconomic series provider with multi-tier failover:
    Tier 1: Sub-millisecond in-memory cache (<0.05ms)
    Tier 2: Fast PostgreSQL MacroSeries database lookup (<15ms)
    Tier 3: Official FRED JSON API (timeout=5.0s)
    Tier 4: Public FRED CSV endpoint (timeout=5.0s)
    Persists newly fetched observations into DB and memory cache.
    """
    now = time.time()
    cached = _FRED_SERIES_CACHE.get(series_id)
    if not force_network and cached and (now - cached["ts"]) < ttl_sec:
        return cached["series"]

    # Tier 2: Check MacroSeries Database Table first (eliminates redundant external latency)
    if not force_network:
        try:
            try:
                from app.db import SessionLocal
                from app.models.db_models import MacroSeries
            except ImportError:
                from backend.app.db import SessionLocal
                from backend.app.models.db_models import MacroSeries

            with SessionLocal() as db:
                rows = db.query(MacroSeries).filter_by(series_id=series_id).order_by(MacroSeries.date.desc()).limit(limit).all()
                if rows and len(rows) >= 5:
                    rows.reverse()
                    dates = [r.date for r in rows if r.value is not None]
                    vals = [float(r.value) for r in rows if r.value is not None]
                    if vals:
                        s = pd.Series(vals, index=pd.DatetimeIndex(dates), name=series_id)
                        _FRED_SERIES_CACHE[series_id] = {"ts": now, "series": s}
                        return s
        except Exception:
            pass

    # Tier 3: Official FRED JSON API (120 req/min with FRED_API_KEY)
    if settings.FRED_API_KEY:
        url = (
            "https://api.stlouisfed.org/fred/series/observations"
            f"?series_id={series_id}&api_key={settings.FRED_API_KEY}&file_type=json"
            f"&sort_order=desc&limit={limit}"
        )
        try:
            with httpx.Client(timeout=5.0) as client:
                r = client.get(url)
                if r.status_code == 200:
                    obs = r.json().get("observations", [])
                    records = []
                    for item in obs:
                        val_str = item.get("value", ".")
                        if val_str not in (".", "", None):
                            try:
                                records.append((pd.to_datetime(item["date"]), float(val_str)))
                            except Exception:
                                continue
                    if records:
                        records.sort(key=lambda x: x[0])
                        s = pd.Series(
                            [x[1] for x in records],
                            index=pd.DatetimeIndex([x[0] for x in records]),
                            name=series_id,
                        )
                        _FRED_SERIES_CACHE[series_id] = {"ts": now, "series": s}
                        _persist_live_fred_series_to_db(series_id, s)
                        return s
        except Exception:
            pass

    # Tier 4: Fallback Public FRED CSV
    csv_url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}"
    try:
        with httpx.Client(timeout=5.0) as client:
            r = client.get(csv_url)
            if r.status_code == 200:
                df = pd.read_csv(io.StringIO(r.text))
                date_col = "DATE" if "DATE" in df.columns else df.columns[0]
                val_col = series_id if series_id in df.columns else df.columns[1]
                df[date_col] = pd.to_datetime(df[date_col], errors="coerce")
                df[val_col] = pd.to_numeric(df[val_col], errors="coerce")
                df = df.dropna(subset=[date_col, val_col]).sort_values(date_col).tail(limit)
                s = pd.Series(df[val_col].values, index=pd.DatetimeIndex(df[date_col]), name=series_id)
                _FRED_SERIES_CACHE[series_id] = {"ts": now, "series": s}
                _persist_live_fred_series_to_db(series_id, s)
                return s
    except Exception:
        pass

    return pd.Series(dtype=float, name=series_id)


def fetch_massive_stock_financials(ticker: str) -> List[Dict[str, Any]]:
    """
    Unified individual stock financial details fetcher:
      Data Scope: https://api.massive.com/stocks/financials/v1/income-statements
      (revenue, operating_income, cost_of_revenue, diluted_earnings_per_share)
      with automatic SEC EDGAR XBRL fallback (`SingleStockXRayEngine.fetch_sec_edgar_xbrl_facts`).
    Replaces legacy Finnhub, Polygon, and Tiingo single-stock financial calls.
    """
    try:
        try:
            from app.quant_engine.stock_analyzer import SingleStockXRayEngine
        except ImportError:
            from backend.app.quant_engine.stock_analyzer import SingleStockXRayEngine
        return SingleStockXRayEngine.fetch_massive_income_statements(ticker, limit=12)
    except Exception:
        return []


def fetch_tiingo_single_ticker(ticker: str, start_date: str = "2024-01-01") -> pd.DataFrame:
    """Fetches daily adjusted close/volume from Tiingo REST API when TIINGO_API_KEY is configured."""
    token = (settings.TIINGO_API_KEY or "").strip()
    if not token or ticker.startswith("^") or "=" in ticker:
        return pd.DataFrame()
    clean_tk = ticker.strip().replace(".", "-")
    url = f"https://api.tiingo.com/tiingo/daily/{clean_tk}/prices"
    headers = {"Authorization": f"Token {token}", "Content-Type": "application/json"}
    params = {"startDate": start_date}
    try:
        with httpx.Client(headers=headers, timeout=5.0) as client:
            r = client.get(url, params=params)
            if r.status_code == 200:
                rows = r.json() or []
                if isinstance(rows, list) and rows:
                    df = pd.DataFrame(rows)
                    df["date"] = pd.to_datetime(df["date"]).dt.tz_localize(None)
                    df = df.set_index("date").sort_index()
                    close_col = "adjClose" if "adjClose" in df.columns else "close"
                    vol_col = "adjVolume" if "adjVolume" in df.columns else "volume"
                    df["Close"] = pd.to_numeric(df.get(close_col), errors="coerce")
                    df["Volume"] = pd.to_numeric(df.get(vol_col, 0), errors="coerce").fillna(0.0)
                    return df[["Close", "Volume"]].dropna(subset=["Close"])
    except Exception:
        pass
    return pd.DataFrame()


def fetch_polygon_single_ticker(ticker: str, start_date: str = "2024-01-01") -> pd.DataFrame:
    """Fetches daily aggregate bars from Massive REST API (`https://api.massive.com/v2/aggs/...`) with Bearer authentication."""
    bearer_key = (settings.MASSIVE_API_KEY or settings.POLYGON_API_KEY or "").strip()
    if not bearer_key or ticker.startswith("^") or "=" in ticker:
        return pd.DataFrame()
    end_date = pd.Timestamp.utcnow().strftime("%Y-%m-%d")
    url = (
        f"https://api.massive.com/v2/aggs/ticker/{ticker}/range/1/day/{start_date}/{end_date}"
        f"?adjusted=true&sort=asc&limit=500"
    )
    headers = {"Authorization": f"Bearer {bearer_key}", "Accept": "application/json"}
    try:
        with httpx.Client(headers=headers, timeout=5.0) as client:
            r = client.get(url)
            if r.status_code == 200:
                results = r.json().get("results", [])
                if results:
                    df = pd.DataFrame(results)
                    df["date"] = pd.to_datetime(df["t"], unit="ms")
                    df = df.set_index("date").sort_index()
                    df["Close"] = df["c"]
                    df["Volume"] = df.get("v", 0)
                    return df[["Close", "Volume"]]
    except Exception:
        pass
    return pd.DataFrame()


def fetch_ohlcv_Slot_with_failover(
    tickers: List[str], period: str = "1y", ttl_sec: int = 600
) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """
    Downloads Close and Volume DataFrames for a list of tickers using yfinance batch first,
    and automatically fills any missing/rate-limited equity/ETF columns via Tiingo -> Polygon.
    """
    key = f"{','.join(sorted(set(tickers)))}_{period}"
    now = time.time()
    cached = _OHLCV_BATCH_CACHE.get(key)
    if cached and (now - cached["ts"]) < ttl_sec:
        return cached["close"], cached["volume"]

    close_df = pd.DataFrame()
    vol_df = pd.DataFrame()
    unique_tks = list(dict.fromkeys(tickers))

    try:
        raw = yf.download(unique_tks, period=period, interval="1d", progress=False, auto_adjust=True)
        if isinstance(raw.columns, pd.MultiIndex):
            if "Close" in raw.columns.levels[0]:
                close_df = raw["Close"].copy()
            elif "Adj Close" in raw.columns.levels[0]:
                close_df = raw["Adj Close"].copy()
            if "Volume" in raw.columns.levels[0]:
                vol_df = raw["Volume"].copy()
        elif not raw.empty:
            tk0 = unique_tks[0]
            close_df = pd.DataFrame({tk0: raw["Close"]})
            vol_df = pd.DataFrame({tk0: raw.get("Volume", pd.Series(dtype=float))})
    except Exception:
        pass

    # Failover check: fill any missing equity/ETF tickers via Tiingo or Polygon
    for tk in unique_tks:
        if tk not in close_df.columns or close_df[tk].dropna().empty:
            t_df = fetch_tiingo_single_ticker(tk)
            if t_df.empty:
                t_df = fetch_polygon_single_ticker(tk)
            if not t_df.empty:
                close_df[tk] = t_df["Close"]
                vol_df[tk] = t_df["Volume"]

    _OHLCV_BATCH_CACHE[key] = {"ts": now, "close": close_df, "volume": vol_df}
    return close_df, vol_df


# Convenient alias for fetch_ohlcv_Slot_with_failover
fetch_ohlcv_with_failover = fetch_ohlcv_Slot_with_failover


def fetch_live_coingecko_prices() -> Dict[str, float]:
    """Fetches live Bitcoin and Ethereum USD spot prices from CoinGecko with keyless fallback."""
    headers = (
        {"x-cg-demo-api-key": settings.COINGECKO_API_KEY, "Accept": "application/json"}
        if settings.COINGECKO_API_KEY
        else {"Accept": "application/json"}
    )
    url = "https://api.coingecko.com/api/v3/simple/price?ids=bitcoin,ethereum&vs_currencies=usd"
    out = {"btc": 0.0, "eth": 0.0}
    try:
        with httpx.Client(timeout=4.5) as client:
            r = client.get(url, headers=headers)
            if r.status_code != 200:
                r = client.get(url)
            if r.status_code == 200:
                js = r.json()
                out["btc"] = float(js.get("bitcoin", {}).get("usd", 0.0) or 0.0)
                out["eth"] = float(js.get("ethereum", {}).get("usd", 0.0) or 0.0)
    except Exception:
        pass
    return out
